# Working on Keyboard Lights

Python 3.13 on Windows, two libraries, no framework.

```
python -m pip install --require-hashes -r requirements.txt
python tests/show.py               the app on a pretend keyboard, http://127.0.0.1:8790/
python keyboard_lights/lights.py   the app on your real one, http://127.0.0.1:8766/
```

## The parts

| File | What it does |
|---|---|
| `lights.py` | Looks, music effects, key effects, the drawing loop, the page's web server |
| `keyboard.py` | The list of allowed messages, and the keyboard on the cable |
| `sound.py` | What the PC plays, as 32 numbers |
| `lastkey.py` | Key glow, Typing heat, F17 |
| `mic.py` | Is an app using a microphone? |
| `personal.py` | Your own colors and `my-keys.json` |
| `battery.py` | Battery level, only for changed firmware |
| `lights.html` | The page |

## Checks

```
python keyboard_lights/lights.py check    every part by itself
python tests/test_program.py              the whole program on a pretend keyboard
python tests/test_music.py                the music effects against a song whose hits are known
```

All three run on every pull request, and so does a setup file that is installed, started, updated and removed. None of them needs a keyboard, and they leave one that is plugged in alone.

## Rules

1. **Nothing that saves.** A new message needs a source, a line in [PROTOCOL.md](PROTOCOL.md), a place on the list in `keyboard.py` and a test.
2. **Give back what was there.** Colors, effect and brightness go back on pause, exit and removal.
3. **Keys are light, not data.** Which key was pressed is never written, logged or sent, and never shows on the page.
   Key effects go to the keyboard only; `GET /state` shows the picture without them.
4. **No fast flashing.** White over a quarter of the board at most three times a second. `test_music.py` counts.
5. **No keyboard firmware in this repository.**

Known limits: two V6 Ultra Hybrids that take turns on one PC while the app runs share one set of own colors, and two Windows users who are signed in at the same time share one running app.

## The films in the README

`python docs/film.py` draws all of them, `python docs/film.py rain` one.

## Other programs

The app answers on `http://127.0.0.1:8766`, only from the same PC.

| Address | |
|---|---|
| `GET /about` | Looks, effects, themes and their options |
| `GET /state` | What is on now, with the color of every key |
| `POST /set` | Change something: `{"look": "rain"}`, `{"bright": 0.8}`, `{"paused": true}` |
| `POST /music` | Send sound: `{"bands": [32 numbers, 0 to 255], "beat": null}`, about 30 times a second. The app's own ears rest meanwhile |
| `POST /quit` | Give the lights back and end |

A `POST` needs the header `Content-Type: application/json`. That keeps other web pages out.

## Make a release

1. Set the version in `keyboard_lights/version.py` and add a part to `CHANGELOG.md`. Merge.
2. Actions, Release, Run workflow: a dry run that only builds and tries the setup file.
3. The owner pushes the tag `v<version>` on that commit of `main`. The run builds, signs a build record, makes a draft and waits.
4. The owner looks at the draft and approves the `release` environment in the run.

Settings this needs: an environment `release` with the owner as required reviewer, no bypass for administrators, limited to tags `v*.*.*`; a tag rule for `v*` that lets only the owner create tags and nobody move or delete them; immutable releases.
