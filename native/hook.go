// Command skill-router-hook relays bounded hook events to the local Python daemon.
// Python owns the event contract, all ranking decisions and the cold-start path.
package main

import (
	"bufio"
	"bytes"
	"context"
	"crypto/hmac"
	"crypto/rand"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"io"
	"net"
	"os"
	"os/exec"
	"path/filepath"
	"strconv"
	"strings"
	"time"
)

type state struct {
	Port           int
	Token, Version string
}

// Keep in sync with daemon.version. A stale daemon goes through Python's update path.
// A mismatch would silently route every prompt through Python, so tests/test_daemon.py
// compares the two and CI requires those tests to run.
func version(pkg, python string) string {
	files, err := os.ReadDir(pkg)
	if err != nil {
		return ""
	}
	fields := []string{pkg, python}
	for _, f := range files {
		if !strings.HasSuffix(f.Name(), ".py") {
			continue
		}
		stamp, err := os.Stat(filepath.Join(pkg, f.Name()))
		if err != nil {
			return ""
		}
		fields = append(fields, f.Name(), strconv.FormatInt(stamp.ModTime().UnixNano(), 10))
	}
	hash := sha256.Sum256([]byte(strings.Join(fields, "\x00")))
	return hex.EncodeToString(hash[:8])
}

// Mirror daemon.home(), which applies Python's expanduser to the setting or its default.
// Other "~user" forms are left as written and go through Python's startup path.
func stateDir() (string, bool) {
	dir := os.Getenv("SKILL_ROUTER_STATE")
	if dir == "" {
		dir = "~/.skill-router"
	}
	if dir == "~" || strings.HasPrefix(dir, "~/") || strings.HasPrefix(dir, "~"+string(filepath.Separator)) {
		home, err := os.UserHomeDir()
		if err != nil {
			return "", false
		}
		dir = filepath.Join(home, dir[1:])
	}
	return dir, true
}

func current(pkg, python string) (state, bool) {
	var s state
	dir, ok := stateDir()
	if !ok {
		return s, false
	}
	file, err := os.Open(filepath.Join(dir, "daemon.json"))
	if err != nil {
		return s, false
	}
	defer file.Close()
	err = json.NewDecoder(io.LimitReader(file, 4096)).Decode(&s)
	return s, err == nil && s.Port > 0 && s.Port <= 65535 && s.Token != "" &&
		s.Version != "" && s.Version == version(pkg, python)
}

// A nil result permits fallback only before the event has been submitted.
func exchange(ctx context.Context, s state, event json.RawMessage, flags []string) []byte {
	conn, err := (&net.Dialer{}).DialContext(ctx, "tcp4", "127.0.0.1:"+strconv.Itoa(s.Port))
	if err != nil {
		return nil
	}
	defer conn.Close()
	deadline, _ := ctx.Deadline()
	if conn.SetDeadline(deadline) != nil {
		return nil
	}
	out := json.NewEncoder(conn)
	out.SetEscapeHTML(false)
	in := bufio.NewReader(io.LimitReader(conn, 1<<20))
	challenge := make([]byte, 16)
	if _, err := rand.Read(challenge); err != nil {
		return nil
	}
	nonce := hex.EncodeToString(challenge)
	if out.Encode(map[string]string{"nonce": nonce}) != nil {
		return nil
	}
	greeting, err := in.ReadBytes('\n')
	var hello struct{ Proof string }
	if err != nil || json.Unmarshal(greeting, &hello) != nil {
		return nil
	}
	mac := hmac.New(sha256.New, []byte(s.Token))
	mac.Write([]byte(nonce))
	if !hmac.Equal([]byte(hello.Proof), []byte(hex.EncodeToString(mac.Sum(nil)))) {
		return nil
	}

	// After dispatch a missing reply cannot tell us whether a rerank was billed.
	empty := []byte("{}")
	if out.Encode(map[string]any{"op": "hook_event", "token": s.Token, "event": event, "flags": flags}) != nil {
		return empty
	}
	line, err := in.ReadBytes('\n')
	var reply struct {
		Result struct{ Hook json.RawMessage }
	}
	if err != nil || json.Unmarshal(line, &reply) != nil || len(reply.Result.Hook) == 0 {
		return empty
	}
	return reply.Result.Hook
}

func run() []byte {
	empty := []byte("{}")
	if len(os.Args) < 5 {
		return empty
	}
	python, pkg := os.Args[1], os.Args[2]
	seconds, err := strconv.ParseFloat(os.Args[3], 64)
	if err != nil || !(seconds >= 0.1 && seconds <= 30) || !filepath.IsAbs(python) || !filepath.IsAbs(pkg) {
		return empty
	}
	ctx, cancel := context.WithTimeout(context.Background(), time.Duration(seconds*float64(time.Second)))
	defer cancel()
	flags := append([]string{"--deadline", os.Args[3]}, os.Args[4:]...)
	raw, err := io.ReadAll(io.LimitReader(os.Stdin, (256<<10)+1))
	var event map[string]json.RawMessage
	if err != nil || len(raw) > 256<<10 || json.Unmarshal(raw, &event) != nil || event == nil {
		return empty
	}
	if os.Getenv("SKILL_ROUTER_DAEMON") != "off" {
		if s, ok := current(pkg, python); ok {
			for key := range event {
				switch key {
				case "cwd", "prompt", "session_id", "hook_event_name":
				default:
					delete(event, key)
				}
			}
			// The shared daemon may have been started in a different project.
			// Let Python resolve relative paths (including symlink/..) from this client.
			var cwd string
			if json.Unmarshal(event["cwd"], &cwd) != nil {
				return empty
			}
			if !filepath.IsAbs(cwd) {
				base, err := os.Getwd()
				if err != nil {
					return empty
				}
				event["client_cwd"], err = json.Marshal(base)
				if err != nil {
					return empty
				}
			}
			data, err := json.Marshal(event)
			if err != nil {
				return empty
			}
			if reply := exchange(ctx, s, data, flags); reply != nil {
				return reply
			}
		}
	}
	const boot = "import sys;sys.path.insert(0,sys.argv.pop(1));from skill_router.hooks import native_fallback;native_fallback()"
	args := append([]string{"-I", "-c", boot, filepath.Dir(pkg)}, flags...)
	cmd := exec.CommandContext(ctx, python, args...)
	cmd.Stdin = bytes.NewReader(raw)
	if reply, err := cmd.Output(); err == nil && json.Valid(reply) {
		return bytes.TrimSpace(reply)
	}
	return empty
}

func main() { fmt.Println(string(run())) }
