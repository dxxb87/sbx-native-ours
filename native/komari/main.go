// komari.so — komari-agent in-process wrapper.
// Pinned upstream: github.com/komari-monitor/komari-agent at commit
// ea0c3a2fbd4800f6d7f29454c4e8ca9acf52f72d (2026-12-17, no release tag
// upstream, so go.mod pins the pseudo-version).
//
// Exported C ABI (payload is a NUL-terminated UTF-8 JSON string):
//
//	StartKomari(payloadJSON) int   non-blocking, 0 = launched
//	KomariStatus() int             see status codes below
//	StopKomari() int               always 1 = unsupported
//
// StartKomari payload: {"args": ["-e", "<endpoint>", "-t", "<token>",
// "--disable-auto-update", "--disable-web-ssh"]} — args exactly as they
// would follow the `komari-agent` binary name. The caller MUST pass
// --disable-auto-update (auto-update ends in os.Exit(42), which would
// kill the host process) and should pass --disable-web-ssh (web SSH
// spawns shell subprocesses, breaking the single-process model).
// Return codes: 0 launched in a goroutine; 1 already started (Komari is
// single-shot per process: once started, Start always returns 1, even
// after it exits — restart the host process to run it again);
// 2 bad payload JSON or empty args.
// WARNING: invalid args make cobra call os.Exit(1) inside Execute,
// which cannot be intercepted and kills the host process. Only pass
// known-good args. Likewise its signal/auto-update shutdown paths call
// os.Exit — stopping Komari means stopping the whole process, which is
// the intended watchdog/platform-restart model.
//
// KomariStatus codes:
//
//	0 = running
//	1 = stopped cleanly (Execute returned normally)
//	2 = error exit (a panic was recovered; note os.Exit paths above
//	    never reach this state because the process is gone)
//	3 = never started
//
// StopKomari always returns 1: komari-agent has no in-process stop API.
package main

/*
#include <stdlib.h>
*/
import "C"

import (
	"encoding/json"
	"fmt"
	"os"
	"sync"

	"github.com/komari-monitor/komari-agent/cmd"
)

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
	mu      sync.Mutex
	status  = statusNotStarted
	started bool
)

func logf(format string, args ...any) {
	fmt.Fprintf(os.Stderr, "[komari] "+format+"\n", args...)
}

//export StartKomari
func StartKomari(cPayload *C.char) C.int {
	mu.Lock()
	defer mu.Unlock()
	if started {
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
	os.Args = append([]string{"komari-agent"}, p.Args...)
	started = true
	status = statusRunning
	go func() {
		final := statusStopped
		defer func() {
			if r := recover(); r != nil {
				logf("panic recovered: %v", r)
				final = statusError
			}
			mu.Lock()
			status = final
			mu.Unlock()
			logf("exited, status=%d", final)
		}()
		cmd.Execute()
	}()
	return 0
}

//export KomariStatus
func KomariStatus() C.int {
	mu.Lock()
	defer mu.Unlock()
	return C.int(status)
}

//export StopKomari
func StopKomari() C.int {
	// komari-agent has no in-process stop API; it exits via
	// signal/os.Exit, i.e. stopping it means stopping the process.
	return 1
}

func main() {}
