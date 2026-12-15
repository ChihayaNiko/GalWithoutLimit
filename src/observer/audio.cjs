const fs = require('node:fs');
const { LoopbackCapture } = require('loopback-capture');

const [pid, seconds, destination] = process.argv.slice(2);
if (!Number.isSafeInteger(Number(pid)) || Number(pid) <= 0) throw Error('Invalid game PID');
const capture = new LoopbackCapture();
const file = fs.openSync(destination, 'wx');
capture.start(Number(pid), chunk => fs.writeFileSync(file, chunk));
console.log(Date.now());
setTimeout(() => {
    try {
        capture.stop();
    } finally {
        fs.closeSync(file);
    }
}, Number(seconds) * 1000);
