# Other keyboards

The app works with one keyboard, because that is the one it was built and tried on. Other Keychron Hybrid boards may use the same messages. To add one, somebody who owns it has to try, carefully.

## What a keyboard needs

1. A light under every key.
2. Firmware that lets the PC set the color of single keys without saving. On the V6 Ultra Hybrid that is message `A8 0A` ([PROTOCOL.md](PROTOCOL.md)).

A keyboard with only a lighting menu in VIA can show one color for the whole board. That is not enough for this app.

## If you own one

Open an issue with the name of the keyboard, its firmware version, and its USB numbers from Device Manager (something like `3434:1860`). With the cable in and Launcher closed, these three questions show if it speaks the same language. They change nothing:

| Question | The V6 Ultra Hybrid answers |
|---|---|
| `01` | `01 00 0C` |
| `A8 01` | `A8 01 00 01` |
| `A8 05` | `A8 05 00 6C`, that is 108 lights |

If the answers look different, stop there. **Do not guess at other messages.** Some save to the keyboard's memory, which wears out, and some erase settings or start the update mode.

What a new keyboard then needs: its number in `keyboard.py`, the number of lights, and the place of every key in a file like `key-positions.json`.
