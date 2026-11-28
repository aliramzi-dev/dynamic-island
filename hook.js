// Claude Code hook -> dynamic island. Reads the hook JSON on stdin and POSTs it to 127.0.0.1:47890/claude.
// Always exits 0 and gives up after 1.5 s, so it can never block or fail a Claude Code session.
const http = require('http');
const quit = () => process.exit(0);
setTimeout(quit, 1500);
let body = '';
process.stdin.setEncoding('utf8');
process.stdin.on('data', c => (body += c));
process.stdin.on('end', () => {
  const req = http.request({
    host: '127.0.0.1', port: 47890, path: '/claude', method: 'POST',
    headers: { 'Content-Type': 'application/json', 'Content-Length': Buffer.byteLength(body) },
  }, res => { res.resume(); res.on('end', quit); });
  req.on('error', quit);
  req.end(body);
});
