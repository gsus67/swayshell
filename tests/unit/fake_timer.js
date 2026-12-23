// A single-shot QML Timer driven by hand. Like the real one it counts elapsed time, so moving the
// wall clock of a test (Date.now) does not move it.
function fakeTimer(interval = 0, triggered = () => {}) {
    return {
        interval, running: false, left: 0,
        restart() { this.running = true; this.left = this.interval; },
        stop() { this.running = false; },
        pass(ms) {
            if (!this.running) return;
            this.left -= ms;
            if (this.left > 0) return;
            this.running = false;
            triggered();
        },
    };
}

// Quickshell's ElapsedTimer: monotonic time since restart(), which only pass() moves.
function fakeElapsed() {
    return {
        passed: 0,
        restart() { this.passed = 0; },
        restartMs() { this.passed = 0; },
        elapsedMs() { return this.passed; },
        pass(ms) { this.passed += ms; },
    };
}

module.exports = {fakeTimer, fakeElapsed};
