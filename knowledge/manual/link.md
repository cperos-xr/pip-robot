# Pip link: robots talking to each other

Two (or more) Pips on the same home network can pair and talk. Each one stays its **own robot**: its own id, name,
memories, settings and brain. Nothing is shared except the messages they send. Code: `robotd/piplink.py`.
Private state: `data/link.json` (id, name, peers and their link tokens; never committed).

## Pairing (owner, once)

On Pip A, with Pip B's address and B's owner API token (B's `data/api_token`):

```
curl -X POST -H "X-Robot-Token: <A's token>" -d '{"url": "http://<B address>:8080", "token": "<B token>"}' http://<A address>:8080/api/link/pair
```

A sends B a pairing offer signed with B's owner token. The two make a fresh **link token** each way and A forgets B's
owner token. A link token opens one thing only: `/api/link/msg`. Each side keeps the token it sends with, and only a
hash of the token it receives. Pairing through the internet tunnel is refused: pair on the home network.

## The protocol (v1)

`POST /api/link/msg` on the peer's normal API port, header `X-Pip-Link: <token>`, body:

```json
{"v": 1, "id": "<random message id>", "from": "<my id>", "to": "<peer id>", "ts": 1765400000.0, "type": "chat", "body": {}}
```

Answer: `{"ok": true, "body": {...}}`, or an HTTP error with `{"ok": false, "error": "..."}`.
The receiver refuses unknown tokens, a `from` that does not match the token, messages over 5 minutes old (clocks!),
and more than 40 messages in 2 s. A message id it has already handled is answered `{"dup": true}` and not acted on twice.

| type | body | what the receiver does | needs |
|---|---|---|---|
| `ping` | the sender's status | keeps it; answers with its own status + what the sender may do (`you_may`) | nothing |
| `say` | `{text, mood?}` | says the words out loud | its **talk** switch for that peer (default on) |
| `chat` | `{text, thread, hops, want_reply, aloud}` | puts it in the feed; if `want_reply`, its brain answers and sends the answer back as a `chat` with `hops + 1` | **talk** |
| `event` | `{kind, text}` | a line in its feed | nothing |
| `drive` | `{x, y, max?}` (-1..1), every 100-200 ms | joystick, like the web app's; stops 0.4 s after the last | its **drive** switch (default OFF) + `motors_enabled` |
| `stop` | `{}` | stops all motion | nothing: any peer may stop you |
| `frame` | `{}` | answers `{jpeg: <base64>}`, a small (320 px, under 24 kB) live camera picture | its **see** switch (default on); never in camera privacy mode |
| `bye` | `{}` | forgets the sender (it unpaired) | nothing |

Each Pip pings every peer every 10 s. A peer that has not answered for 35 s shows as offline. A ping also tells the
receiver the sender's current address, so a new DHCP address is followed by itself.

**Conversations end by themselves:** a chat stops being answered at `link.max_hops` (default 4, so two answers
each). Brain answers to peers are capped at `link.brain_replies_per_day` (default 60). A peer's words reach the brain
in the peer's own name (never as "Owner") and count as **outside text**, like a web page: after one, RoboDev and
social posts wait for the owner's tap.

**The receiver always decides.** Its own switches, `motors_enabled`, `motor_max`, the peer's `drive_max` (default 60)
and the motor board's own limits apply to every message. A peer can never unlock motors.

## Owner API

| call | body | |
|---|---|---|
| `GET /api/link` | | me (id, name), peers (online, last seen, round trip, their status, switches), last messages |
| `POST /api/link/pair` | `{url, token}` | pair with another Pip (above) |
| `POST /api/link/peer` | `{peer, perms: {talk, drive, drive_max}, url?}` | set what a peer may do on THIS Pip |
| `POST /api/link/talk` | `{peer, text, want_reply, aloud}` | this Pip says something to a peer; its brain may answer |
| `POST /api/link/send` | `{peer, type, body}` | send any message type as this Pip |
| `POST /api/link/name` | `{name}` | the name this Pip goes by (peers pick it up on the next ping) |
| `POST /api/link/forget` | `{peer}` | unpair (tells the peer) |
| `POST /api/link/stop_all` | `{}` | stop this Pip and tell every peer to stop |
| `POST /api/link/converse` | `{peer, topic, aloud}` | this Pip's brain writes an opening line about the topic, then the chat runs by itself |
| `GET /api/fleet` | | this Pip's full status + every peer (the fleet page polls it) |
| `GET /api/fleet/frame?peer=me\|<id>` | | a small camera picture of this Pip or of a peer (through the link, at most 1 a second per peer) |

## The fleet page (all Pips on one page)

`http://<any Pip>:8080/fleet` (owner sign-in; also linked from Settings > Pip link). Any Pip can be the page: it
shows itself and every peer it is paired with, side by side: online, battery (charging, low), mood, motors, brain,
code version, round trip, a live camera picture each, the switches (what each peer may do on THIS Pip) and what each
peer lets this Pip do. Below: the conversation between the Pips, "give them a topic", "say this line", and a
**STOP ALL** button. Through the internet tunnel of one Pip you see the others too: the pictures and status come over
the link, so the other Pips need no tunnel of their own. Owner actions on a peer itself (its settings, unlocking its
motors) stay in that Pip's own app ("its own app" link, home network only): one Pip can never act as the owner of another.

`peer` = the peer's name or id ("" when there is only one). Config `link`: `enabled`, `max_hops`,
`brain_replies_per_day`, `speak_chat` (say chat lines out loud when asked to).

## For the brain

Tools `peers` (who is linked, online, battery, mood, who may drive whom) and `message_peer` (start a conversation).
When a peer talks, the brain's reply goes back by itself; `message_peer` is refused during that turn.
A new Pip on a phone goes by "Pip Mobile" until it picks its own name.

## Not yet (ideas)

Peer driving from the fleet page (joystick per Pip); a queue for messages to an offline peer; signed (HMAC) messages
instead of a bearer token, for networks you do not trust.
