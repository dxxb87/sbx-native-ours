// sbx.so — sing-box v1.14.8 in-process wrapper (build tags: with_quic,with_utls).
//
// Exported C ABI (all payloads are NUL-terminated UTF-8 JSON strings;
// every function is safe to call from a single watchdog thread, calls are
// serialized internally):
//
//	StartSingBox(payloadJSON) int   non-blocking, 0 = started
//	StopSingBox() int               0 = stopped
//	SingBoxStatus() int             0 running / 1 clean stop /
//	                                2 error exit / 3 never started
//	GenerateTLSKeyPair(payloadJSON) int
//	GenerateRealityKeyPair(payloadJSON) int
//
// StartSingBox payload: {"config": "...", "workingDir": "..."}
//   - config: path to a sing-box JSON config file, OR the config JSON
//     itself inline (detected by a leading '{' after trimming spaces).
//   - workingDir: optional. If non-empty it is created (0755) if needed
//     and the WHOLE HOST PROCESS chdirs into it before sing-box starts,
//     so relative paths inside the config resolve there. The chdir is a
//     process-global side effect and is NOT undone by StopSingBox.
//     Return codes: 0 ok; 1 already running; 2 bad payload JSON;
//     3 config file unreadable; 4 config parse error; 5 box create error;
//     6 box start error; 7 workingDir create/chdir error.
//     On any non-zero return nothing is left running; Start may be retried.
//
// StopSingBox return codes: 0 ok; 1 not running; 2 close error
// (the instance is discarded either way, so Start may be called again).
// Start/Stop cycles are supported (POC verified 10 clean cycles).
//
// GenerateTLSKeyPair payload:
// {"certPath": "...", "keyPath": "...", "serverName": "..."}
//
//	Generates an EC P-256 self-signed certificate (CN + SAN = serverName,
//	IP SAN if serverName is an IP literal; KeyUsage digitalSignature +
//	keyEncipherment, ExtKeyUsage serverAuth, valid from 1h ago for
//	10 years) with the Go standard library only — no openssl subprocess.
//	certPath gets PEM "CERTIFICATE" (0644), keyPath gets PKCS#8 PEM
//	"PRIVATE KEY" (0600). Parent directories are created (0755).
//	Existing files are NEVER overwritten (identity must stay stable
//	across restarts): if both files already exist and are non-empty,
//	returns 10 and touches nothing — callers should treat 10 as success.
//	If exactly one of them exists non-empty, returns 11 (partial pair,
//	nothing touched; delete the leftover and retry to regenerate).
//	Empty (0-byte) files count as missing and are replaced.
//	Other codes: 0 generated; 2 bad payload JSON; 3 missing field;
//	20 generation/write error (any half-written pair is removed).
//
// GenerateRealityKeyPair payload: {"keyPath": "..."}
//
//	Generates an X25519 key pair (32 random bytes, clamped exactly like
//	sing-box's own `generate reality-keypair`, which uses wgtypes) and
//	writes keyPath (0600, parent dirs created 0755) as exactly two lines:
//	    PrivateKey: <base64url, no padding>
//	    PublicKey: <base64url, no padding>
//	Same no-overwrite semantics: existing non-empty file -> 10, untouched
//	(treat as success); 0 generated; 2 bad payload; 3 missing field;
//	20 generation/write error.
//
// Diagnostics go to stderr prefixed "[sbx]". Payload contents (which may
// contain UUIDs/passwords) are never logged.
package main

/*
#include <stdlib.h>
*/
import "C"

import (
	"context"
	"crypto/ecdh"
	"crypto/ecdsa"
	"crypto/elliptic"
	"crypto/rand"
	"crypto/x509"
	"crypto/x509/pkix"
	"encoding/base64"
	"encoding/json"
	"encoding/pem"
	"errors"
	"fmt"
	"math/big"
	"net"
	"os"
	"path/filepath"
	"strings"
	"sync"
	"sync/atomic"
	"time"

	box "github.com/sagernet/sing-box"
	"github.com/sagernet/sing-box/experimental/deprecated"
	"github.com/sagernet/sing-box/include"
	"github.com/sagernet/sing-box/log"
	"github.com/sagernet/sing-box/option"
	"github.com/sagernet/sing/service"
)

type startPayload struct {
	Config     string `json:"config"`
	WorkingDir string `json:"workingDir"`
}

var (
	mu       sync.Mutex
	instance *box.Box
	cancel   context.CancelFunc
	// status mirrors the bot/komari Status encoding:
	// 0 running / 1 clean stop / 2 error exit / 3 never started.
	// Atomic so the watchdog can poll without contending with Start/Stop.
	status atomic.Int32
)

func init() { status.Store(3) }

//export SingBoxStatus
func SingBoxStatus() C.int {
	return C.int(status.Load())
}

func logf(format string, args ...any) {
	fmt.Fprintf(os.Stderr, "[sbx] "+format+"\n", args...)
}

//export StartSingBox
func StartSingBox(cPayload *C.char) C.int {
	mu.Lock()
	defer mu.Unlock()
	if instance != nil {
		logf("already running")
		return 1
	}
	if cPayload == nil {
		logf("nil payload")
		status.Store(2)
		return 2
	}
	var p startPayload
	if err := json.Unmarshal([]byte(C.GoString(cPayload)), &p); err != nil {
		logf("bad payload: %v", err)
		status.Store(2)
		return 2
	}
	if p.WorkingDir != "" {
		if err := os.MkdirAll(p.WorkingDir, 0o755); err != nil {
			logf("workingDir create: %v", err)
			status.Store(2)
			return 7
		}
		if err := os.Chdir(p.WorkingDir); err != nil {
			logf("workingDir chdir: %v", err)
			status.Store(2)
			return 7
		}
	}
	var content []byte
	if strings.HasPrefix(strings.TrimSpace(p.Config), "{") {
		content = []byte(p.Config)
	} else {
		var err error
		content, err = os.ReadFile(p.Config)
		if err != nil {
			logf("read config: %v", err)
			status.Store(2)
			return 3
		}
	}
	globalCtx := include.Context(service.ContextWith(context.Background(), deprecated.NewStderrManager(log.StdLogger())))
	var options option.Options
	if err := options.UnmarshalJSONContext(globalCtx, content); err != nil {
		logf("parse config: %v", err)
		status.Store(2)
		return 4
	}
	ctx, cancelFn := context.WithCancel(service.ExtendContext(globalCtx))
	inst, err := box.New(box.Options{Context: ctx, Options: options})
	if err != nil {
		cancelFn()
		logf("create: %v", err)
		status.Store(2)
		return 5
	}
	if err := inst.Start(); err != nil {
		inst.Close()
		cancelFn()
		logf("start: %v", err)
		status.Store(2)
		return 6
	}
	instance = inst
	cancel = cancelFn
	status.Store(0)
	return 0
}

//export StopSingBox
func StopSingBox() C.int {
	mu.Lock()
	defer mu.Unlock()
	if instance == nil {
		return 1
	}
	err := instance.Close()
	instance = nil
	if cancel != nil {
		cancel()
		cancel = nil
	}
	if err != nil {
		logf("close: %v", err)
		status.Store(2)
		return 2
	}
	status.Store(1)
	return 0
}

// fileState reports whether path exists with non-zero size. A 0-byte file
// counts as missing (it carries no identity worth preserving).
func fileState(path string) (exists bool, err error) {
	st, err := os.Stat(path)
	if errors.Is(err, os.ErrNotExist) {
		return false, nil
	}
	if err != nil {
		return false, err
	}
	if st.IsDir() {
		return false, fmt.Errorf("%s is a directory", path)
	}
	return st.Size() > 0, nil
}

// writeNewFile writes data to path with O_EXCL (never overwrites),
// creating parent directories. A 0-byte placeholder is removed first.
func writeNewFile(path string, data []byte, perm os.FileMode) error {
	if dir := filepath.Dir(path); dir != "" && dir != "." {
		if err := os.MkdirAll(dir, 0o755); err != nil {
			return err
		}
	}
	if st, err := os.Stat(path); err == nil && st.Size() == 0 && !st.IsDir() {
		if err := os.Remove(path); err != nil {
			return err
		}
	}
	f, err := os.OpenFile(path, os.O_WRONLY|os.O_CREATE|os.O_EXCL, perm)
	if err != nil {
		return err
	}
	if _, err := f.Write(data); err != nil {
		f.Close()
		os.Remove(path)
		return err
	}
	if err := f.Chmod(perm); err != nil { // defeat umask surprises on key files
		f.Close()
		os.Remove(path)
		return err
	}
	return f.Close()
}

type tlsPayload struct {
	CertPath   string `json:"certPath"`
	KeyPath    string `json:"keyPath"`
	ServerName string `json:"serverName"`
}

//export GenerateTLSKeyPair
func GenerateTLSKeyPair(cPayload *C.char) C.int {
	if cPayload == nil {
		return 2
	}
	var p tlsPayload
	if err := json.Unmarshal([]byte(C.GoString(cPayload)), &p); err != nil {
		logf("tls bad payload: %v", err)
		return 2
	}
	if p.CertPath == "" || p.KeyPath == "" || p.ServerName == "" {
		logf("tls missing certPath/keyPath/serverName")
		return 3
	}
	certExists, err := fileState(p.CertPath)
	if err != nil {
		logf("tls certPath: %v", err)
		return 20
	}
	keyExists, err := fileState(p.KeyPath)
	if err != nil {
		logf("tls keyPath: %v", err)
		return 20
	}
	if certExists && keyExists {
		return 10 // pair already present, untouched; treat as success
	}
	if certExists != keyExists {
		logf("tls partial pair exists (cert=%v key=%v), refusing to overwrite", certExists, keyExists)
		return 11
	}

	key, err := ecdsa.GenerateKey(elliptic.P256(), rand.Reader)
	if err != nil {
		logf("tls generate key: %v", err)
		return 20
	}
	serial, err := rand.Int(rand.Reader, new(big.Int).Lsh(big.NewInt(1), 128))
	if err != nil {
		logf("tls serial: %v", err)
		return 20
	}
	now := time.Now()
	tmpl := &x509.Certificate{
		SerialNumber:          serial,
		Subject:               pkix.Name{CommonName: p.ServerName},
		NotBefore:             now.Add(-time.Hour),
		NotAfter:              now.AddDate(10, 0, 0),
		KeyUsage:              x509.KeyUsageDigitalSignature | x509.KeyUsageKeyEncipherment,
		ExtKeyUsage:           []x509.ExtKeyUsage{x509.ExtKeyUsageServerAuth},
		BasicConstraintsValid: true,
	}
	if ip := net.ParseIP(p.ServerName); ip != nil {
		tmpl.IPAddresses = []net.IP{ip}
	} else {
		tmpl.DNSNames = []string{p.ServerName}
	}
	der, err := x509.CreateCertificate(rand.Reader, tmpl, tmpl, &key.PublicKey, key)
	if err != nil {
		logf("tls create cert: %v", err)
		return 20
	}
	keyDER, err := x509.MarshalPKCS8PrivateKey(key)
	if err != nil {
		logf("tls marshal key: %v", err)
		return 20
	}
	certPEM := pem.EncodeToMemory(&pem.Block{Type: "CERTIFICATE", Bytes: der})
	keyPEM := pem.EncodeToMemory(&pem.Block{Type: "PRIVATE KEY", Bytes: keyDER})
	// Key first: if the cert write then fails, remove the key so a retry
	// does not trip the partial-pair guard (11) on our own leftovers.
	if err := writeNewFile(p.KeyPath, keyPEM, 0o600); err != nil {
		logf("tls write key: %v", err)
		return 20
	}
	if err := writeNewFile(p.CertPath, certPEM, 0o644); err != nil {
		os.Remove(p.KeyPath)
		logf("tls write cert: %v", err)
		return 20
	}
	return 0
}

type realityPayload struct {
	KeyPath string `json:"keyPath"`
}

//export GenerateRealityKeyPair
func GenerateRealityKeyPair(cPayload *C.char) C.int {
	if cPayload == nil {
		return 2
	}
	var p realityPayload
	if err := json.Unmarshal([]byte(C.GoString(cPayload)), &p); err != nil {
		logf("reality bad payload: %v", err)
		return 2
	}
	if p.KeyPath == "" {
		logf("reality missing keyPath")
		return 3
	}
	exists, err := fileState(p.KeyPath)
	if err != nil {
		logf("reality keyPath: %v", err)
		return 20
	}
	if exists {
		return 10 // already present, untouched; treat as success
	}
	var priv [32]byte
	if _, err := rand.Read(priv[:]); err != nil {
		logf("reality rand: %v", err)
		return 20
	}
	// Clamp exactly like wgtypes.GeneratePrivateKey, which sing-box's
	// `generate reality-keypair` uses.
	priv[0] &= 248
	priv[31] = (priv[31] & 127) | 64
	ecdhPriv, err := ecdh.X25519().NewPrivateKey(priv[:])
	if err != nil {
		logf("reality key: %v", err)
		return 20
	}
	pub := ecdhPriv.PublicKey().Bytes()
	content := "PrivateKey: " + base64.RawURLEncoding.EncodeToString(priv[:]) + "\n" +
		"PublicKey: " + base64.RawURLEncoding.EncodeToString(pub) + "\n"
	if err := writeNewFile(p.KeyPath, []byte(content), 0o600); err != nil {
		logf("reality write: %v", err)
		return 20
	}
	return 0
}

func main() {}
