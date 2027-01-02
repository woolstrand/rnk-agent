# Play scenarios

A scenario is a way of playing with the robot that a supervisor (Claude
in a terminal session, or a person) runs and steers. Each has a playbook
here and its own state folder, `state/<name>/`.

| Scenario | What the robot does | Playbook |
|---|---|---|
| `hunt` | Chases the kids; the script moves, the supervisor names players and talks | [hunt.md](hunt.md) |
| `companion` | Listens, answers questions, carries out requests | [companion.md](companion.md) |

Switching:

    .venv/bin/python tools/scenario.py start companion
    .venv/bin/python tools/scenario.py start hunt --minutes 5   # stops companion first
    .venv/bin/python tools/scenario.py status
    .venv/bin/python tools/scenario.py stop

Tools shared by all scenarios:

- `tools/wait_heard.py --state-dir state/<name> --since <cursor>`: blocks
  until someone says something (or `--timeout`), prints the phrases and
  the next cursor. Phrases the robot itself said are hidden.
- `tools/say.py --volume 1.5 --log state/<name>/said.jsonl "..."`: speak
  through the robot's speaker. The `--log` lets the listener recognise
  the robot's own voice. Runs in its own process: never holds up motion.
  It exits with an error (code 2) when no Bluetooth speaker is connected,
  instead of playing to the Pi's built-in output where nobody hears it:
  don't hide its output. (A dropped speaker once swallowed ten answers.)
- `tools/robot.py move|rotate|look|stop`: move, turn, look (saves a frame
  with the distance/direction overlay).

Before starting any scenario: the control panel (rnk-server) must run
for the video stream, the speaker must be the Pi's output
(`tools/say.py --check`), and the robot should be on open floor.

All speech is in Russian.
