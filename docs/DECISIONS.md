# Decisions

| #   | Date       | Decision                                                 | Reason         |
| --- | ---------- | -------------------------------------------------------- | -------------- |
| 1   | 2026-12-28 | The project is open source, on GitHub                    | Owner's choice |
| 2   | 2026-12-28 | A plan is written and approved before anything is built  | Owner's choice |
| 3   | 2026-12-28 | The repository is `ha-cm11a`, shown as "X10 CM11A"       | Owner's choice |
| 4   | 2026-12-28 | MIT licence                                              | Owner's choice |
| 5   | 2026-12-28 | It lives under the GitHub account `andocromn`; commits use GitHub's private no-reply address | Owner's choice; keeps a real address out of public commits |
| 6   | 2026-12-28 | `CLAUDE.md` is public and written for this project, with nothing about private systems | Owner's choice |
| 7   | 2026-12-28 | The first version covers what plan 0001 lists            | Owner's choice |
| 8   | 2026-12-28 | Turning on at a set brightness sends "on", then a dim to stop the fade partway | Owner's experience: "on" fades up slowly and a dim interrupts it. Avoids a flash to full. To be confirmed per module in phase 5 |
| 9   | 2026-12-28 | Levels are set exactly where the module allows it; otherwise uncertain levels are re-found by dimming fully first | Owner's experience: remotes bypass the CM11A, which can miss commands, so a tracked level can't be trusted. Proposed, pending approval of plan 0001 |
| 10  | 2026-12-28 | Plan 0001 is approved, for phases 1 to 4 | Owner's choice |
| 11  | 2026-12-28 | Needs Home Assistant 2026.10 or later | Oldest release it was tested on |
| 12  | 2026-12-28 | "Fades up when turned on" starts switched on, with a 2 second fade, for relative-only lights | Owner's experience of these modules, and Heyu's timing of a newer one. To be corrected in phase 5 |
