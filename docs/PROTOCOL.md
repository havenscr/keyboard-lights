# The messages

What the Keychron V6 Ultra Hybrid (`3434:1860`) understands on its cable, as far as this app uses it. Found with a real keyboard on firmware 1.0.1 and 1.0.2. This is not official documentation.

Messages go over the raw HID channel: usage page `FF60`, 32 bytes, filled up with zeros. The keyboard answers each one with 32 bytes that start the same way.

| Message | What it does | Answer |
|---|---|---|
| `01` | VIA version | `01 00 0C` |
| `08 03 01` | Read the brightness of the board | `08 03 01 vv` |
| `08 03 02` | Read the number of the light effect | `08 03 02 ee` |
| `07 03 01 vv` | Set the brightness. Not saved | the same |
| `07 03 02 ee` | Set the effect. Not saved. `17` is "every key its own color" | the same |
| `A8 01` | Version of the color messages | `A8 01 00 01` |
| `A8 05` | How many lights | `A8 05 00 6C` |
| `A8 09 ss nn` | Read `nn` colors from light `ss` on, 9 at most | `A8 09 00`, then hue, saturation, value for each |
| `A8 0A ss nn` and `nn` times `hh ss vv` | Set colors. Not saved | `A8 0A 00` |

## Two that save

`09` and `A8 02` write to the keyboard's permanent memory. The app refuses to send them, and so should you: that memory wears out, and live lights would write many times a second.

## Good to know

- Hue, saturation and value are 0 to 255. The keyboard ignores the value of single keys: only the brightness of the whole board counts. That is why no single key can be dark.
- Sending all 108 colors takes 12 messages, about 9 ms. The app draws 30 pictures a second and sends only what changed.
- The lights of a full-size board are counted from the top left, row by row.
- Only one program can use the channel at a time. Close Keychron Launcher first.

## Over 2.4 GHz

Keychron's firmware does not take these messages over the receiver. The code for it is here (`Air` in `lights.py`, and `battery.py`), because it works with changed firmware. That firmware belongs to Keychron, so this project does not hand it out and cannot help with it. The code stays switched off unless `my-keys.json` says `"radio": true`.
