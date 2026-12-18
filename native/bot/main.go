// bot.so — cloudflared in-process wrapper.
// Pinned upstream: github.com/cloudflare/cloudflared
// v0.0.0-20261217131526-73fc76dfd2d2 (release 2026.12.2, commit 73fc76d).
// go.mod carries ALL of upstream's replace directives (urfave/cli fork,
// cloudflare quic-go fork, yaml.v3, prometheus/golang_client): replaces
// in a dependency's go.mod do not apply to consumers, so they must be
// copied here to build/behave like the official binary.
//
// Exported C ABI (payload is a NUL-terminated UTF-8 JSON string):
//
//	StartCloudflared(payloadJSON) int   non-blocking, 0 = launched
//	StopCloudflared() int               0 = graceful stop requested
//	CloudflaredStatus() int             see status codes below
//
// StartCloudflared payload: {"args": ["tunnel", ...]} — args exactly as
// they would follow the `cloudflared` binary name, e.g. quick tunnel:
//
//	["tunnel","--edge-ip-version","auto","--no-autoupdate",
//	 "--protocol","http2","--logfile","<path>","--loglevel","info",
//	 "--url","http://localhost:8001"]
//
// or fixed tunnel: ["tunnel","run","--token","<token>"].
// The tunnel domain (quick tunnel) is scraped by the caller from the
// --logfile, same as with the standalone binary.
// Return codes: 0 launched in a goroutine (NOT yet proof the tunnel is
// up — poll CloudflaredStatus; bad args/token surface there as 2);
// 1 already running; 2 bad payload JSON or empty args.
// After the goroutine exits (status 1 or 2) Start may be called again
// in the same process; this restart path is best-effort (upstream keeps
// some package-level state) and a full process restart is the fallback.
//
// CloudflaredStatus codes:
//
//	0 = running (including "stop requested, still shutting down")
//	1 = stopped cleanly (graceful stop, or exit without error)
//	2 = error exit (Run returned an error, cli tried to os.Exit with a
//	    non-zero code, or a panic was recovered) — watchdog should act
//	3 = never started
//
// StopCloudflared: closes the grace-shutdown channel and returns
// immediately (0); status stays 0 until the goroutine actually exits,
// then becomes 1. Return 1 if not running (never started, already
// stopped/exited, or stop already requested). Stop is NOT verified
// against a live tunnel yet (sandbox quick tunnel is 403-blocked);
// treat a status stuck at 0 after Stop as "restart the process".
//
// cli.OsExiter is intercepted: upstream error paths call os.Exit, which
// would kill the host process; here the exit code is recorded instead
// and folded into CloudflaredStatus. Args are never logged, and any
// --token value is redacted from error messages before logging.
package main

/*
#include <stdlib.h>
*/
import "C"

import (
	"encoding/json"
	"fmt"
	"os"
	"strings"
	"sync"
	"sync/atomic"

	"github.com/cloudflare/cloudflared/cmd/cloudflared/cliutil"
	"github.com/cloudflare/cloudflared/cmd/cloudflared/tunnel"
	"github.com/urfave/cli/v2"
)

const version = "2026.12.2"

type payload struct {
	Args []string `json:"args"`
}

const (
	statusRunning    = 0
	statusStopped    = 1
	statusError      = 2
	statusNotStarted = 3
)

var (
	mu       sync.Mutex
	status   = statusNotStarted
	shutdown chan struct{}
	stopping bool
	exitCode atomic.Int32 // last intercepted cli.OsExiter code for current run
)

func logf(format string, args ...any) {
	fmt.Fprintf(os.Stderr, "[bot] "+format+"\n", args...)
}

// redactSecrets removes --token values from s so errors can be logged.
func redactSecrets(args []string, s string) string {
	for i, a := range args {
		if a == "--token" && i+1 < len(args) && args[i+1] != "" {
			s = strings.ReplaceAll(s, args[i+1], "<redacted>")
		}
		if strings.HasPrefix(a, "--token=") {
			if v := strings.TrimPrefix(a, "--token="); v != "" {
				s = strings.ReplaceAll(s, v, "<redacted>")
			}
		}
	}
	return s
}

//export StartCloudflared
func StartCloudflared(cPayload *C.char) C.int {
	mu.Lock()
	defer mu.Unlock()
	if status == statusRunning {
		return 1
	}
	if cPayload == nil {
		return 2
	}
	var p payload
	if err := json.Unmarshal([]byte(C.GoString(cPayload)), &p); err != nil {
		logf("bad payload: %v", err)
		return 2
	}
	if len(p.Args) == 0 {
		logf("empty args")
		return 2
	}
	os.Setenv("QUIC_GO_DISABLE_ECN", "1")
	exitCode.Store(0)
	// Intercept os.Exit: urfave/cli's HandleExitCoder would otherwise
	// terminate the whole host process on tunnel errors.
	cli.OsExiter = func(code int) {
		exitCode.Store(int32(code))
		logf("cli exit intercepted: %d", code)
	}
	graceShutdownC := make(chan struct{})
	bInfo := cliutil.GetBuildInfo("", version)
	tunnel.Init(bInfo, graceShutdownC)
	app := &cli.App{
		Name:     "cloudflared",
		Version:  version,
		Flags:    tunnel.Flags(),
		Commands: tunnel.Commands(),
		Action:   cliutil.ConfiguredAction(tunnel.TunnelCommand),
	}
	shutdown = graceShutdownC
	stopping = false
	status = statusRunning
	args := append([]string{"cloudflared"}, p.Args...)
	go func() {
		final := statusStopped
		defer func() {
			if r := recover(); r != nil {
				logf("panic recovered: %v", r)
				final = statusError
			}
			mu.Lock()
			// A stop we requested counts as clean even if Run also
			// returned an error while shutting down.
			if stopping {
				final = statusStopped
			}
			status = final
			shutdown = nil
			stopping = false
			mu.Unlock()
			logf("exited, status=%d", final)
		}()
		err := app.Run(args)
		if err != nil {
			logf("exited with error: %s", redactSecrets(p.Args, err.Error()))
			final = statusError
		} else if code := exitCode.Load(); code != 0 {
			// cli handled the error itself and tried to os.Exit(code).
			logf("exited via intercepted cli exit code %d", code)
			final = statusError
		}
	}()
	return 0
}

//export StopCloudflared
func StopCloudflared() C.int {
	mu.Lock()
	defer mu.Unlock()
	if status != statusRunning || stopping || shutdown == nil {
		return 1
	}
	stopping = true
	close(shutdown)
	return 0
}

//export CloudflaredStatus
func CloudflaredStatus() C.int {
	mu.Lock()
	defer mu.Unlock()
	return C.int(status)
}

func main() {}
