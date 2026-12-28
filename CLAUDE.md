# Working rules

For anyone working on this project with Claude Code, and for Claude itself. The **owner**
([@andocromn](https://github.com/andocromn)) decides what the project does and approves changes. A
**contributor** is anyone else working on it.

A request from the owner wins over this file. Mention any conflict.

## Working together

- **Plan first.** A feature is built from a plan in `docs/plans/` that the owner has approved. A
  go-ahead to build covers every phase of that plan, except steps on real hardware.
- **Do what was asked, no more.** Suggest other ideas separately.
- **Ask before anything that is hard to undo.** Otherwise make the reasonable call and say so.
- **Never take silence as a yes.** Ask unanswered questions again.
- **Be honest about uncertainty.** Check facts that may have changed, such as versions, licences and
  Home Assistant's rules, and say what is untested.
- **Plans can change** for a reason: propose it, explain it, and record the decision.

## Writing

- Plain language. Explain a technical term the first time it appears.
- Use they/them for people.
- Never assume who owns a machine, or that the reader wrote the code.

## Documents

| File                           | What it is                                                                             |
| ------------------------------ | -------------------------------------------------------------------------------------- |
| `README.md`                    | What the project does and how to use it. Kept current with the code                    |
| `docs/plans/`                  | One plan per feature. Phases are marked as they finish                                 |
| `docs/DECISIONS.md`            | Numbered decisions. Old rows are never edited; a newer row can replace an older one    |
| `docs/OPEN-QUESTIONS.md`       | Things still to decide. An answered one is removed and logged as a decision            |
| `docs/PRODUCTION-READINESS.md` | Things knowingly left for later. Ticked off by the change that settles them            |

## Git and GitHub

- Work happens on branches and reaches `main` through a pull request that passes its checks. The
  first files are the one exception.
- Never force-push a shared branch.
- Publishing a release, or submitting to the Marketplace or HACS, needs the owner's OK each time.

## Tests

- Tests change with the code, and the pull request says which ones changed and why.
- **Never weakened** without the owner's agreement:
  - the CM11A protocol tests
  - the test that the integration never writes the CM11A's stored timers and macros
- A change to a screen comes with screenshots.

## Licences

- The project is MIT licensed. Libraries it depends on must be permissive (MIT, BSD, Apache 2.0, ISC
  or similar).
- **No code is copied** from Heyu (GPL), XTen2MQTT (proprietary) or any other X10 program. The
  protocol code is written from the CM11A protocol document and from watching a real CM11A.

## Real hardware

- X10 commands switch real lights and appliances. Sending one, or setting the CM11A's clock, needs
  the OK of the person whose hardware it is, in that session.
- Never cause a fault on purpose on real hardware. Use the simulated CM11A.

## Privacy

- **Nothing about a real house goes in the repository,** its issues or its tests: device names,
  addresses, host names, network details, schedules or logs. Examples are made up.
- Secrets and tokens are never printed or committed.
- Personal notes go in `CLAUDE.local.md`, which git ignores.
