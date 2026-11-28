# Local load and red-team runs

Run `make redteam` with the stack up to execute five fixed-seed synthetic feature
attacks against the API container's scoring code. The runner first checks the
local API health endpoint. It does not submit or mutate reports; the attack
inputs are generated in-process.

Run `make load` with the stack up and k6 installed to execute
`tests/load/k6/stack.js`. It makes 1,000 one-shot console-user health requests,
30 synthetic report submissions, and opens five simultaneous call-stream
WebSocket connections. The report rows are synthetic and remain in the local
database until its volume is removed. The call scenario measures WebSocket
handshake/connections only: it does not send encrypted metadata or audio and
therefore does not measure ASR throughput. A configured call-stream keyring is
needed for the server to keep the connections open beyond its configuration
check.

The script rejects non-loopback targets. It fails unless HTTP and WebSocket
request p95 is at most 2 seconds and every check passes. Set
`KIBICHI_BASE_URL` to another loopback address when using a non-default local
port.
