# Nuts & Milk Japan audio names

These display names follow the native call sites, checked against the local
Japan disassembly. Original codec IDs and labels stay stable, so naming changes
do not invalidate saved scores. Audible resemblance alone is not used as proof.
The codes M01–M08 and S01–S13 identify the extracted catalog entries below. The
table is self-contained; no private listening sheet is required.

| Code | Entry           | Display name                 | Native evidence / shared use                                                                                                         |
| ---- | --------------- | ---------------------------- | ------------------------------------------------------------------------------------------------------------------------------------ |
| M01  | `sequence-f43d` | Round clear                  | `$CC3E → $F144`, goal reached and round completion.                                                                                  |
| M02  | `sequence-f49d` | Round start                  | `$C3C4 → $F163`, round initialization.                                                                                               |
| M03  | `sequence-f4d0` | Life lost                    | `$DAF4 → $F182`, death countdown; not restricted to the final life.                                                                  |
| M04  | `sequence-f37a` | Title / ending theme         | `$ECF6`, `$C813 → $F046`; also used by the ending sequence.                                                                          |
| M05  | `sequence-f3da` | Extra life                   | `$C916 → $F064`; `$C91E–$C92E` increases and stores lives, capped at nine.                                                           |
| M06  | `sequence-f503` | Stage theme · odd rounds     | `$F01B` triangle theme selection.                                                                                                    |
| M07  | `sequence-f544` | Stage theme · even rounds    | Alternate `$F01B` triangle theme.                                                                                                    |
| M08  | `sequence-f37b` | Bonus theme                  | `$C3FA → $F039`, bonus gameplay audio path.                                                                                          |
| S01  | `effect-f585`   | Collect fruit / bonus reward | `$D10E → $F09A`, collectible collision; reused at `$CE32` during bonus completion.                                                   |
| S02  | `effect-f58b`   | Reward / actor hit           | `$CAAF`, `$D640`, `$CE3D → $F0B1`; helicopter hit, enemy interaction and bonus reward. A single fruit-only name would be misleading. |
| S03  | `effect-f591`   | Jump                         | `$DFD1`, `$DEDA → $F10C`, jump input / another jump after landing.                                                                   |
| S04  | `effect-f594`   | Stun enemy                   | `$D29D → $F0C8`; aligned actor contact in `$D267` changes the actor state and sprite before playing it.                              |
| S05  | `effect-f597`   | Land on a platform           | `$DEA3 → $F128`; falling player meets terrain other than ladder code 3; spring code 7 takes another path.                            |
| S06  | `effect-f599`   | Hit · lose life              | `$D669–$D675 → $F0E8`; collision death state `$57=2`.                                                                                |
| S07  | `effect-f5aa`   | Pause / resume               | `$C585` and `$C5C6 → $F08D`; Start-controlled pause loop stores and restores OAM.                                                    |
| S08  | `effect-f5b6`   | Timer warning                | `$CB99–$CB9D → $F080`, fewer than ten timer units.                                                                                   |
| S09  | `effect-f5b9`   | Bonus-round intro            | `$C410–$C434 → $F004`, enabled when `$C262` reports the stage's bonus-mode value.                                                    |
| S10  | `effect-f5da`   | Long fall                    | `$DD05–$DD13 → $EFED`; falling phase `$51=$12`, fifth update. It precedes the water-contact test and is not itself the splash.       |
| S11  | `noise-0`       | Splash · tail                | `$F2A4`, drowning state `$57=1`, countdown `$55=$2B`.                                                                                |
| S12  | `noise-1`       | Splash · middle              | Same path at `$55=$2E`.                                                                                                              |
| S13  | `noise-2`       | Splash · start               | Same path at `$55=$31`, after water entry sets countdown `$32` at `$DD2C–$DD32`.                                                     |

S11–S13 are components of one native splash, in the order S13 → S12 → S11. Their
separate previews audition one extracted noise setting each; they are not three
independent in-game explosion or splash variants. The host preview remains a
bounded synthesis rather than a complete emulation of every game state.

Bonus triangle uses 64 notes from $F37B with stride three ($F289-$F29D), sharing
the title score's second lane. Earlier 191-byte contiguous bonus documents still
build with edits at their original owner addresses; Listen samples their native
lane. Newly prepared documents expose only those 64 notes.
