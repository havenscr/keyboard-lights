# Keys you changed in Keychron Launcher

You can skip this page. It is for people who put other functions on their keys and want the app to know.

Without it, a key that sends Ctrl+Shift+V lights Ctrl, Shift and V when you press it, not the key under your finger. The app cannot read this from the keyboard, so you tell it in a small file:

`%LOCALAPPDATA%\KeyboardLights\my-keys.json`

```json
{
  "names": { "○": "Dictate", "Voice": "Mute" },
  "sends": { "○": ["Ctrl", "Win", "Space"], "Ins": ["Ctrl", "Shift", "V"] },
  "media": { "△": "previous", "□": "play", "✕": "next" }
}
```

| Part | What it does |
|---|---|
| `names` | What the picture on the page shows on that key, up to 12 letters |
| `sends` | The keys that a key sends, in order, so its own light glows |
| `media` | Keys that send `previous`, `play` or `next` |

Name a key by what is printed on it, as on the page: `Esc`, `F5`, `Ins`, `Caps`, `Voice` (right of PrtSc), `Light`, `○ △ □ ✕`. For the number pad write `Num 7`. A number from 10 to 107 counts the lights from the top left.

Start the app again after a change. If it does not understand a part, the page says which one.

## A key that changes the look

Put **F17** on any key in Launcher, for example on the light key. Each press then steps to the next moving look.
