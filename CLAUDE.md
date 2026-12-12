# CLAUDE.md

Guidance for Claude Code working in this repository on the owner's computer.

## What this is

Chronoscope is a QNX Global Hackathon entry (category: Developer Tooling & Host Tools).
It is a real-time scheduling insight tool for QNX OS 8.0:

- `agent/`: C agent that runs on the QNX target and streams thread states and wake-up
  latency as NDJSON. `platform_qnx.c` is the QNX code; `platform_linux.c` exists only so
  the agent can be tested on Linux.
- `examples/rt-workload/`: QNX program that reproduces timing faults on demand.
- `host/chronoscope/`: Python 3.9+ standard-library-only analyzer, CLI, web server and the
  web app in `web/` (plain HTML, CSS, JavaScript; no build step, no npm packages).
- `samples/`: simulated recordings. `submission/`: Devpost text, video script, checklist.

Hackathon facts: submissions close **Tuesday 15 December 2026, 2:00 PM ET**
(8:00 PM in Lagos). The project must run on QNX OS 8.0, the repository must be public with
the MIT licence visible on GitHub, the README must state the QNX version, the target and
the toolchain, and the demo video must be under 3 minutes and use no copyrighted music or
third-party trademarks.

## Everyday commands

```bash
make test            # agent tests (Linux build) + all host tests; must pass before any push
make demo            # dashboard on simulated data at http://127.0.0.1:8750
PYTHONPATH=host python3 -m chronoscope --help
make samples         # regenerate samples/ after simulator changes
```

Run a single host test module: `cd host && python3 -m unittest tests.test_analysis -v`.

## Building and running on QNX (needs the owner's QNX SDP 8.0)

The SDP is licensed to the owner and installed by them; never try to download or install
it yourself.

```bash
source ~/qnx800/qnxsdp-env.sh          # adjust to where SDP 8.0 is installed
make qnx                                # x86_64 for QEMU; ARCH=aarch64le for Raspberry Pi 4
mkdir -p ~/qnxvm && cd ~/qnxvm && mkqnximage --type=qemu --arch=x86_64 --build --run
TARGET=$(cd ~/qnxvm && mkqnximage --getip)
scp agent/build/qnx-x86_64/chronoscope-agent examples/rt-workload/build/qnx-x86_64/rt-workload root@$TARGET:/tmp/
ssh root@$TARGET /tmp/chronoscope-agent --port 7878 &
PYTHONPATH=host python3 -m chronoscope serve --agent $TARGET:7878 --open
```

The QNX code was written against the QNX 8.0 documentation and syntax-checked, but it has
**not yet been compiled with the real SDP**. The first `make qnx` is the moment to fix
any header or API mismatch. Likely spots, all in `agent/src/platform_qnx.c` and
`examples/rt-workload/rt_workload.c`: the `procfs_status` field names in
`walk_process()`, the `_thread_name` struct in `thread_name()`, `_NTO_CHF_PRIVATE`
availability in `cs_ptimer_create()`, and `pthread_setname_np` in `cs_probe.c`. Keep the
behaviour described in `docs/HOW_IT_USES_QNX.md`, and update that document if a function
name changes.

After it runs on the target, check:

1. The `hello` record shows `"os":"QNX"`, the real CPU count, and probe priority 60
   (`ssh root@$TARGET /tmp/chronoscope-agent --stdout --duration 2 | head -3`).
2. `rt-workload inversion --cpu 0` produces the "Unbounded priority inversion" finding
   within about 10 seconds, and `inherit` does not.
3. Record a real run for the repository: `PYTHONPATH=host python3 -m chronoscope record
   --agent $TARGET:7878 --duration 60 -o samples/qemu-inversion.ndjson`, then mention it in
   the README.

## Before the first push

The commits were made under a placeholder identity. Set the owner's identity and rewrite
the author on every commit before pushing (ask the owner for the name and email to use):

```bash
git config user.name  "Their Name"
git config user.email "their-github-email@example.com"
git rebase -r --root --exec 'git commit --amend --no-edit --reset-author'
git branch -M main
```

If `git status` shows the `.svg` files as modified with an added `<metadata>` block, that
is content-provenance metadata added when the files were saved to the shared folder. It is
harmless: commit it (`git commit -am "brand: provenance metadata"`) or keep the original
with `git checkout -- brand host/chronoscope/web`.

Then create an empty **public** GitHub repository named `chronoscope` (ask the owner;
creating it is their decision), and:

```bash
git remote add origin https://github.com/<owner>/chronoscope.git
git push -u origin main
```

After pushing, confirm on GitHub that the About panel shows "MIT license" and that the
Actions CI run is green. Replace `<your-fork-url>` in `README.md` and `docs/CODELAB.md`
with the real repository URL, and add a screenshot of the dashboard at
`docs/screenshot.png` referenced near the top of the README.

## Hosting the demo

`Dockerfile` serves the read-only public demo (`--public`, simulated showcase data):

```bash
docker build -t chronoscope-demo . && docker run --rm -p 8750:8750 chronoscope-demo
```

Any container host that sets `$PORT` works. Never run the public demo without `--public`:
without it, visitors could point the server at other hosts or upload files.

## Rules for changes

- Keep the host app dependency-free (Python standard library only, no CDN or npm code in
  `web/`). The Content-Security-Policy in `server.py` blocks external resources.
- Insert target-provided strings (process and thread names) as text, never as HTML.
- Any simulated data must stay labelled as simulated in the UI and reports.
- Never commit secrets, the SDP, licence files from myQNX, or recordings from someone
  else's system.
- Commit messages: short imperative summary, prefixed with the area (`agent:`, `host:`,
  `web:`, `docs:`).
