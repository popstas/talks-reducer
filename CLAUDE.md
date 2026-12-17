# Repository Guidelines

- Keep the documentation in `README.md` in sync with recent feature changes and CLI options.
- When modifying the Python code, favor clear function-level docstrings over inline comments for new logic.
- Run available linters or sanity checks when adding dependencies; document any skipped checks in your PR description.
- For documentation-only changes, describe the rationale behind updates so future contributors understand the context.
- Keep Python formatting consistent by running `black` and `isort` (configured via `pyproject.toml`) before committing code changes.

# Pull request naming

Create name using angular commit message format.
`feat:` and `fix:` are using in CHANGELOG.md. It's a release notes for users. Name your PRs in a way that it's easy to understand what was changed. Forbidden to use `feat:` and `fix:` prefixes for chore tasks that don't add new features or fix bugs.

Name examples:

- feat: Add 480p small preset option
- fix: Switch to static-ffmpeg for bundled ffprobe
Look at the commit history to get more examples.

### Graphical Interface

- **Simple mode** — the default experience shrinks the window to a large drop
zone, hides the manual run controls and log, and automatically processes new
files as soon as you drop them. Uncheck the box to return to the full layout
with file pickers, the Run button, and detailed logging.
- **Input drop zone** — drag files or folders from your desktop, click to open
the system file picker, or add them via the Explorer/Finder dialog; duplicates
are ignored. In the full layout it is pinned to `DROP_ZONE_FULL_HEIGHT` (50px,
scaled by `layout.scaled_pixels` from `tk scaling`) by `apply_drop_zone_height`:
`input_frame` stops propagating and its row in `main_frame` loses its weight, so
the zone no longer grows and shrinks as Cut video or Advanced open — the log row
takes the slack instead. The configured frame height adds back `2 * PADDING`,
because the frame's padding sits inside it and the visible zone is the label.
Simple mode restores the weight and propagation, so there the zone still fills
the window.
- **Glue multiple inputs** — when a run resolves to 2+ media files (a multi-file
drop, a picker selection, or a folder that expands), the worker asks
`_ask_glue_confirmation` — a `messagebox.askyesno` marshalled onto the UI thread
with the worker blocking on a `threading.Event`, since the dialog cannot be
raised from the processing thread. **Yes** then opens the **Glue order** dialog
(`_ask_glue_order` → `gui/glue_dialog.py:open_glue_order_dialog`, same
UI-thread/`Event` pattern): the parts start sorted by file name
(`sort_glue_inputs`, natural digit order) because drop order and `os.listdir`
order say nothing about recording order, and the user reorders them with ↑/↓,
Alt+↑/↓ or dragging. The reordered list decides the concat order *and*
`glue_source`, so the first row names the output. Cancelling that dialog raises
`ProcessingAborted` (status "Aborted") instead of silently processing the parts
separately. The confirmed order then routes the queue through
`glue.prepare_glued_input` (`_maybe_glue_inputs`), which concatenates the parts
into a `glue_*` directory under the temp folder **before** the local/remote
branch, so remote mode uploads one file too; `_cleanup_glue_workspace` removes
that directory in the worker's `finally`. The glued temp file keeps the **first**
part's *name*, and the output is renamed onto the first part's *folder* via
`pipeline.resolve_output_path(options, source=glue_source)` — without that
override the result would be written inside the temp directory and deleted with
it. The remote path gets the same treatment by wrapping
`default_remote_destination` so it names the download after the glue source
rather than the temp input. Nothing is persisted: the question is asked on every
multi-file run, and a single file never triggers it.
- **Presets** — user-named bundles of processing settings (`resolution` — `orig`/`1080p`/
`720p`/`480p` — `silent_speed`, `sounded_speed`, `silent_threshold`, `video_codec`, a
sparse `fps` cap stored as `"30"`/`"60"`/`"orig"`, and the boolean `vad` — "Speedup no voice") stored in the
shared `settings.json` (`presets` key) via `talks_reducer/presets.py` and applied
read-only on every surface (Simple mode, Web UI, OBS dock, CLI `--preset`). Presets
are **sparse**: every value field on `Preset` is `Optional`, `to_dict()` stores only
the fields that are set, and `preset.present_fields()` reports them. Apply/CLI/match
all skip absent fields (`apply_preset_to_gui`, `_apply_preset_to_args`,
`preset_to_web_controls` return sparse control maps, `match_preset` compares only
present fields — a zero-field preset never matches). `load_presets()` seeds six
`DEFAULT_PRESETS` on first run when the key is absent — **Compatible** (720p ×10 h.264 at
source fps, the first-run default on every surface), **Optimal** (720p ×10 h.265, source fps), **Voice**
(Optimal plus `vad=True`), **Smallest** (480p ×10
h.265, 30 fps), **Compress** (1080p 30 fps h.264, silence ×1) and the deliberately sparse **mp3** (no
resolution, so it leaves the video settings alone). They are named for the outcome rather
than the settings, since the values are one hover away (`describe_preset`). `"1080p"` used to
mean *no scaling* in stored presets; once it became a real downscale, existing lists would have
silently started scaling, so `settings.json` carries a `presets_version` marker (`2` when it was introduced, `3` now — see below) and
`load_presets()` rewrites stored `"1080p"` to `"orig"` (and adds `fps: "orig"` to presets
with a resolution but no fps, since a sparse preset otherwise inherits the previous preset's cap)
exactly once — without the marker an old
`"1080p"` could not be told from a new one on a later load. `GUIPreferences` lists the marker in `_EXTERNALLY_OWNED_KEYS`, because its wholesale rewrite
would otherwise drop it and re-run the migration. Fresh installs seed the v2 defaults
and write the marker; existing lists never pick up the new default values — with one
deliberate exception: `presets_version` is now `3`, and the v3 migration (`_migrate_v2_entries`)
adds `vad: false` to every stored *full* preset (one carrying `silent_speed`; sparse presets such
as mp3 are left alone) and inserts the default **Voice** preset after **Optimal** (appended when
there is no Optimal; skipped when a preset already named `voice` exists or the stored list is
empty — a user who deleted every preset must not get back a lone Voice that every surface would
then open on and apply). The explicit `vad: false` is
what keeps the new field from leaking — a sparse preset applies only what it states, so without
it, picking Optimal after Voice would leave voice detection on. Each marker step runs once
(`1`→`2`→`3`), so the `"1080p"` rewrite and the Voice insertion never repeat. An emptied
list persists as `[]`. Each surface opens on the remembered `selected_preset`, else
the first preset (`layout.seed_initial_preset`, `server.resolve_initial_web_preset`,
dock `populatePresetDropdown`). **Simple mode** replaces the old
`simple_speedup_frame`/`simple_codec_frame` with a single `Preset` dropdown
(`simple_preset_var`) plus a preset-row **Open output** checkbox
(`simple_open_output_check`, shares `open_after_convert_var`); selecting a preset
fans its fields onto the underlying vars via `layout.apply_preset_to_gui` and
persists the choice via `set_selected_preset`. The selector is hidden when
`load_presets()` returns `[]` (manual resolution checkboxes return). **Advanced
mode** adds a management strip (a `SegmentedChoice` preset row + **Save as… / Update / Delete**):
editing any knob flips the selection to **"Custom"** via `presets.match_preset`. That row is
buttons rather than a dropdown so every preset is visible at once; **Custom** is a real option in
it, and because presets can be added, renamed, reordered or deleted while the window is open,
`refresh_preset_dropdowns` calls `advanced_preset_control.set_options(preset_options(...))`, which
destroys and rebuilds the buttons instead of reconfiguring a `values` list. Every preset button
carries a hover summary of what the preset applies (`presets.describe_preset` →
`Option.tooltip`) — one `Label: value` line per **present** field, so a sparse preset visibly
lists only the settings it controls; **Custom**'s tooltip explains why it is selected. The
labels come from `presets.PRESET_FIELD_LABELS`/`CODEC_LABELS`, which
`preset_dialog.FIELD_SPECS` also derives from, so the tooltip and the Save-dialog checkboxes
cannot drift apart. Simple mode keeps its
`ttk.Combobox` — its 470px-wide window has no room for a row of preset-name buttons.
Save/Update open `preset_dialog.open_save_preset_dialog` — a name field plus a
checkbox per param (Create-link style) returning `(name, selected_fields)`;
`layout.build_sparse_preset` captures only the checked fields, so presets can be
partial. Update pre-checks the existing preset's `present_fields()`. **↑/↓** buttons
reorder the selected preset via `presets.move_preset`/`layout.move_advanced_preset`
(order is shared and decides the first-default). Persistence routes through
`presets.save_presets` (pure `add_preset`/`update_preset`/`delete_preset`/`move_preset`)
and refreshes every dropdown. The CLI applies `--preset NAME` before explicit flags
(`cli._apply_preset_to_args`, precedence explicit > preset > default), resolution
expanded to `--no-small`/`--small --1080`/`--small --720`/`--small --480` and `fps` to
`--fps`; `--list-presets` prints names. The Web UI `Preset` dropdown (`server.build_interface`) inits its controls
from the default preset and persists selection on change. The OBS dock serves
`GET /presets` and, when presets exist, shows the dropdown as the primary control,
**moving** the resolution/speed selects into the ⚙️ settings panel and back on
**Custom** (`dock.html`, `obsDock.preset` `localStorage`), sending a `preset` field
that `dock_server.build_args` maps to `--preset NAME`. The dock's FPS radios stay in the ⚙️
panel permanently, like Codec (the preset/Custom logic never relocates them); with a preset
selected the preset's own `fps` applies and the FPS control is ignored. The dock's controls use
squared 4px corners to match OBS and cap the preset select width for a single-line row.
- **Basic options** — the panel (`layout.py`, inside `options_frame`) is a plain `ttk.Frame`
sitting flush under the Preset strip: it used to be a `ttk.Labelframe`, but an empty
`labelwidget` still reserves a full text line, which — with the frame's own `pady` — is what left
a wide gap under the presets. It is a **flat run of labelled rows with no group captions**: the
old `BASIC OPTIONS` / `SPEED & SILENCE` / `OUTPUT` / `PROCESSING & APPEARANCE` headings (and the
`add_group_heading` helper and `Heading.TLabel` style behind them) are gone, since every row is
already labelled and the captions only spent vertical space. Spacing carries the grouping
instead: `SETTING_ROW_PADY` (`(12, 0)`) above every option row, and the deliberately wider
`PRESET_ROW_PADY` (`(36, 24)`) around the Preset strip so it reads as its own band rather than as
the first of the rows. Row `pady` is therefore a shared constant, not a per-row literal — a row
that hardcodes its own gap drifts out of the rhythm the moment either constant changes.
The panel renders its choice-style
settings as `SegmentedChoice` (`talks_reducer/gui/segmented.py`) — one `ttk.Button` per option,
styled `Segment.TButton`/`SelectedSegment.TButton` (added in `theme.py`)
— instead of the `tk.Scale` sliders it used to use. **Codec** leads the rows, directly under
**Resolution**: the two together describe the output file, so they read as a pair before the
timing knobs. It offers h.264/h.265/av1/mp3, each with its own tooltip ("Faster", "25%
smaller", "No advantages", "Audio only" — text that used to sit in parentheses in the label);
**Add codec suffix** sits to its right. **FPS** (30/60/orig, default orig) is a plain
`SegmentedChoice` on `fps_var`, like Codec, at grid row 3 directly under it, so **Silent**
through **Theme** each moved down one row. **Silent**
speed offers 10/5/2/1 (custom 1–10, default 10 — every row leads with its
strongest option and opens on it); **Sounded** speed offers 1/1.3/1.5/2 (custom
0.75–10, default 1 — 1.3 and 1.5 are newly reachable now that the old slider's 0.25 quantization
is gone); **Threshold** offers 0.01/0.03/0.05/0.10 (custom 0–`THRESHOLD_MAXIMUM`, which is
0.9 — past that the detector calls almost the whole track silence — default 0.01), the group
carries one tooltip listing what each value trims, and a narrow `?` link (`HelpLink.TButton`,
`webbrowser.open` on
`THRESHOLD_ARTICLE_URL`, the telegra.ph write-up on trimming silence before speech-to-text
breaks) sits in the setting's **label**, not in the value row — `add_segmented`'s `help_url`
builds the label as a frame holding the text plus the link and exposes it as
`control.help_button`. **Mode** offers Local/Remote and carries the whole
remote group on its own line — the address `ttk.Entry` (`SERVER_URL_WIDTH`), **Discover**, then
the readiness text, in that order. **Discover** is styled `Segment.TButton` so it matches the
height and inset of the mode buttons beside it (a plain `ttk.Button` inherits ttk's eleven-character
minimum width and a taller padding, leaving it standing above the row), and the entry hugs both
neighbours with the shared `SERVER_URL_GAP` (4px) instead of the row's wider spacing, so mode
buttons + entry + Discover read as one control group. `server_url_row` and `remote_status_label` are both packed
into the Mode row's frame, so `update_processing_mode_visibility` hides them with
`pack_forget` and re-packs the row `before=remote_status_label` to keep that order. **Theme**
offers OS/Light/Dark. A trailing `…` slot on the custom-range controls swaps itself for an
inline `ttk.Entry` — Enter **and focus-out** both commit (clamped to the control's bounds), so
clicking away never discards a typed value; only Escape cancels, and a non-number falls back to
the last committed value. Once a value is committed the slot **stays** an entry so it can be edited in
place; only clicking one of the preset options clears it back to `…`. Button and entry are sized
to match (`CUSTOM_SLOT_WIDTH`, plus the near-padless `CustomSegment.TButton`/`SegmentEntry.TEntry`
styles, both in `CUSTOM_SLOT_FONT`) so the swap never reflows the row at any display scaling. Every bound control traces its variable and is registered into
`gui._slider_updaters` through `layout.add_segmented`'s `apply_and_persist` wrapper, so
`apply_preset_to_gui` and presets applied on other surfaces keep moving the buttons exactly as
they moved the sliders they replaced — losing a key from `_slider_updaters` makes presets stop
applying silently, with no error. `gui._sliders` — the list `theme.py` iterates to restyle
`tk.Scale` widgets — now holds only the two Cut video range sliders (`cut_start_slider`,
`cut_end_slider`); a continuous time position stayed a slider because it isn't a small set of
choices. The **Silence speedup** macro row (**Silence ×10** / **Silence ×5** / **No speedup**, keyed
`silence_x10`/`silence_x5`/`compress_only`) is
also a `SegmentedChoice` (`gui.basic_preset_control`, `variable=None`, highlighted externally via
`update_basic_preset_highlight`); **Silence ×5** (`gui.reset_basic_button`) used to disable
itself when the sliders already matched the defaults, but a button rendered as "selected" must
not simultaneously be disabled, so `update_basic_reset_state` no longer disables it — clicking
it always re-applies the defaults. The **Speedup no voice** checkbox (`gui.vad_check`, bound to
`vad_var`) is packed into `basic_presets_frame` right after that macro row, so it reads as part of
the Silence speedup row and Simple mode hides it with the rest of the basic options. It is packed
with `VALUE_ROW_TRAILING_GAP` (12px), the same gap as **Add codec suffix** after the Codec buttons
and the long-pause group after the Silent buttons — not `CHECKBOX_ROW_GAP` (24px), which belongs to
the Simple mode / Open output / Cut video row. While it is on,
`update_threshold_for_vad` calls `SegmentedChoice.set_enabled(False)` on the Threshold control and
swaps its tooltip (`set_tooltip`) for `VAD_THRESHOLD_TOOLTIP`, because the detector replaces the
volume threshold and a live-looking control that does nothing misleads. `set_enabled` blocks only
user input: `set_value` keeps writing the bound variable, since presets still apply values to a
locked control, and `set_options` rebuilds the row in the remembered state. The checkbox **is**
persisted (`vad_enabled`, written by `on_vad_change` and read when `vad_var` is created), but startup
then re-applies the remembered (else first) preset, and a preset that carries `vad` — every full
default preset does since v3 — overwrites it; only a sparse preset without `vad`, or an empty preset
list, leaves the remembered value standing. Document it that way, not as "not remembered". Three more
Advanced rows (**VAD threshold**, **Voice padding, ms**, **Min pause, ms**, persisted as
`vad_threshold`/`vad_padding_ms`/`vad_min_silence_ms`) are added with
`layout.add_segmented(..., basic=False)`: the flag keeps a row out of `_basic_defaults`/`_basic_variables`, so the
**Silence ×5** reset macro and the basic-preset highlight never touch it — these knobs tune a
feature rather than describe the output. In Simple mode `_resolve_vad_argument` ignores `vad_var` entirely —
a value remembered from an Advanced session must not leak into a mode with no checkbox — so only the
selected preset decides, with one exception: a launch that stated `--vad`/`--no-vad` (or a preset
with `vad`, as the OBS dock sends) stores it in `gui._seeded_vad`, which wins in Simple mode until
`_apply_simple_preset` clears it on the user's first preset pick. Seeded fps and resolution need no
such flag because they are plain var values a later preset pick overwrites; `vad_var` is never read
in Simple mode, so its override has to be held and released explicitly.
- **Long pause speed** — `Speedup x[20] pauses longer than [60] seconds` trails the **Silent**
buttons on the same line: `add_segmented(..., value_row=True)` wraps the buttons in a frame
(`control.value_row`) and `layout.build_long_pause_controls` packs the checkbox
(`long_pause_enabled_var`) and two centred (`justify="center"`) `ttk.Entry` fields
(`long_pause_speed_text_var`, `long_pause_seconds_text_var`) after them. It is **not** a preset field and is kept out of
`_basic_defaults`/`_slider_updaters`. Entries commit on Enter/FocusOut through
`layout.parse_clamped` (speed 1–100, seconds 5–3600, a non-number restores the persisted value),
and `_collect_arguments` parses the entry *text* with the same helper so a value typed but not
committed still counts. Persisted as `long_pause_enabled`/`long_pause_speed`/`long_pause_seconds`;
ignored in Simple mode; dropped by `remove_only_overrides`. A seeded launch (`--long-pause-speed` on a shortcut) is held in `gui._seeded_long_pause`, not in the row's variables, so it never persists the checkbox; it wins in both modes until the user toggles the checkbox or commits an entry. `_input_to_output_filename(long_pause_speed=...)` adds `_speedup` when the long-pause speed applies, even at 1/1 regular speeds. Remote: endpoint positions 19–20
after the vad four, which the client fills with "off" when only long pause is on;
`ServerTooOldError` names the first missing feature by parameter count (vad < 19, long pause < 21).
- **Resolution** — a `SegmentedChoice` (**1080p** / **720p** / **480p** / **orig**) in the basic options
panel, replacing the old **Small video** + **480p** checkboxes. `orig` leaves the source
resolution untouched and corresponds to the CLI's `--no-small`. The control is a *projection*:
`small_var` and `small_height_var` (an `IntVar` of 480/720/1080, persisted as `small_height`
and migrated from the legacy `small_video_480` by `preferences.resolve_stored_small_height`)
remain the source of truth that presets, the seeded-launch CLI flags and `_collect_arguments`
read, so clicking a button fans onto them (`layout.apply_resolution_choice`, which writes the
height *before* `small_var` so the trace never sees a stale height) and a trace on both writes
`resolution_var` back (`layout.resolution_from_small`) — that is what makes an applied preset move the buttons.
Because the control lives inside `basic_options_frame`, which Simple mode hides, a Simple-mode
session with **zero** presets now has no resolution control at all (the checkboxes used to
cover that case).
- **Open after convert** — controls whether the exported file is revealed in
your system file manager as soon as each job finishes. Its checkbox shares one packed row
(`checkbox_row1`) with **Simple mode** and **Cut video**, gap `layout.CHECKBOX_ROW_GAP`.
**Simple mode** is packed *first* because it is the only one of the three never hidden:
`apply_simple_mode` `pack_forget`s the other two and re-`pack`s them on the way back, and a
re-packed widget rejoins at the **end** of the row — so anything packed behind them would
shift on every toggle, and the two restore calls must stay in Open-output-then-Cut-video
order. Every `pack` of those two (build *and* both restore paths) passes the same
`CHECKBOX_ROW_GAP`, or a toggle silently collapses the spacing.
- **Cut video** — an **Advanced-only** checkbox (`apply_simple_mode` hides
`cut_check`/`cut_panel` in Simple mode) that reveals a collapsible trim panel
with two linked range sliders (start ≤ end, range `0..duration`), each paired
with an editable `ttk.Entry` time field (`cut_start_text_var`/`cut_end_text_var`),
all on **one** row — `Start [slider][time]  End [slider][time]  [Convert] [Remove only]`
(columns 0–7, the two sliders sharing the slack via `uniform="cut_slider"`,
`CUT_SLIDER_LENGTH` only their minimum) — so Convert and Remove only are a single
line tall. The Remove row sits below it, with **Mark cuts…** under Convert spanning
the Remove only column too, so both rows end at the same edge. On file-select the
slider range is seeded from `get_video_duration` (ffprobe). The entries mirror
the handles as `HH:MM:SS.mmm` via `format_timecode(..., milliseconds=True)` and
accept manual edits parsed by `parse_timecode` (`_on_cut_entry_commit`), so
milliseconds can be typed directly. When **Cut video** is on (always Advanced),
dropping a file does **not** auto-convert
(`InputController._cut_requires_manual_convert`); the user reviews the trim and
clicks **Convert** (`_update_cut_convert_button` shows the button only in that
state). `_collect_arguments` ignores the trim entirely while Simple mode is on,
so a persisted `cut_enabled` flag never trims there. When applied the GUI emits
the same keep-range used by the `--cut-start`/`--cut-end` CLI flags as
`cut_start_seconds`/`cut_end_seconds` (in/out timestamps, end `0` = EOF) into
`ProcessingOptions` locally or into `service_client.send_video` for the remote
path; when off the trim args are omitted. The enabled flag plus the last
start/end values persist via `GUIPreferences` (`cut_enabled`, `cut_start`,
`cut_end`).
  **Remove middle fragments** (`gui/cut_marks_ui.py`, `talks_reducer/cut_marks.py`): the panel's
  **Remove** label carries a `?` link (`gui.remove_help_button`, `HelpLink.TButton`) to
  `layout.REMOVE_ARTICLE_URL`, the telegra.ph how-to, because the `c`/`C` marking keys are not
  discoverable from the panel. The **Remove** entry (`remove_ranges_text_var`) mirrors `gui.remove_ranges`, parsed by
  `cut_marks.parse_ranges_text` (en dash accepted). The `<video>.cuts.json` sidecar is the source of
  truth: `load_for_current_input` reads it on input change (`_on_inputs_updated`) and on a seeded
  launch (`_populate_initial_inputs`), `commit_text` writes it back but only when the ranges actually
  changed, so a load never rewrites the file. **Mark cuts…** (`open_marker`) launches the player found by
  `find_player` via `build_player_command` with `--process-instance=multi` (without it mpv.net hands the
  file to a running instance and the child exits at once, so the GUI sees no close) and the bundled
  `resources/talks_reducer_cuts.lua` (`c` start/finish, `C` undo). Marks return through a temp JSON
  passed as `--script-opts=talks_reducer_cuts-file=...` because Lua `io.open` may not handle non-ASCII
  paths; Python copies the result into the sidecar. **Remove only** runs `remove_only_overrides` (speeds
  1/1, no scaling, no fps cap, `vad` forced off with its settings dropped, codec kept). In the pipeline `_resolve_remove_ranges` feeds
  `chunks.apply_remove_ranges`, which splits chunks and tags removed ones `REMOVED_SPEED_INDEX`
  (infinite speed: zero audio samples, collapsed `setpts`); a run with ranges names the output with a
  `_cut` token (`has_cut`). CLI: `--remove`/`--remove-file`. Local-only (remote fails with `Remove ranges
  are local-only`), a single file in the GUI, and Simple mode ignores ranges.
- **Watch directory** — an **Advanced** setting (`watch_check`,
`watch_directory_entry`, `watch_browse_button` in `advanced_frame`, auto-hidden
in Simple mode) that lets you pick a folder for `WatchController`
(`talks_reducer/gui/watch.py`) to poll (~2s) for its most-recently-modified
video. The controller owns a dynamic `watch_button` in `status_frame`, sharing
that slot with the Stop/Open/Drop button via `refresh_button`: it reads
**"Convert `<filename>`"** for a raw recording, or **"Open last"** when the
newest file's name already contains a processed marker (`_speedup` or
`_small`). The button itself is visible in both Simple and Advanced modes even
though the folder chooser is Advanced-only. The enabled flag and chosen path
persist via `GUIPreferences` (`watch_enabled`, `watch_directory`). **Convert**
queues the recording only at click time, so with an empty queue the Cut video
sliders take their range from `WatchController.pending_input()` (the raw
candidate, never an "Open last" output) via `gui._cut_source_path`;
`refresh_candidate` calls `gui._on_watch_candidate_changed` only when the newest
file changes, so the 2s poll does not re-run ffprobe. Without that fallback the
sliders kept their `0..0` range and could not be moved before converting.
- **Advanced** — reveals optional controls for the output path, temp folder,
timing/audio knobs mirrored from the command line, and an appearance picker
that can force dark or light mode or follow your operating system. The block
is taller than the full layout can show, so its rows live in a scroll area
(`gui/scrollable.py:ScrollableFrame` → `gui.advanced_area`): `advanced_container`
is what `toggle_advanced`/`apply_simple_mode` show and hide, `advanced_canvas`
hosts the inner `advanced_frame` every row is built into — never `grid` that
inner frame, the canvas owns it. `layout.refit_advanced` sets the canvas height
to `advanced_space_left` (main's actual height minus everything else at its
requested size, the log counted at `LOG_MIN_LINES`), never below
`ADVANCED_MIN_HEIGHT`; the formula ignores the canvas's current height, so a
refit converges in one step. The log keeps its `LOG_MIN_LINES` only while the
space left exceeds that minimum: at the minimum 1070×900 window with Cut video
on, the rest of the layout needs ~874px, so Advanced sits at its 80px floor and
grid squeezes the log to about one line (in server-managed mode the log and the
Connected clients panel share the squeeze — `set_activity_visible` weights the
panel's row only while it is shown, since Tk gives slack even to an empty
weighted row). `schedule_advanced_refit` collapses bursts into one
`after_idle`, fired by `<Configure>` on `main_frame` (window resize), `log_frame`
(the only weighted row left in the full layout, so it resizes whenever a
sibling such as Cut video changes height) and `advanced_frame` (its own rows).
The scrollbar shows only when the content does not fit; the wheel is bound with
`bind_all` but `scroll_by_wheel` acts only over the block and only while it
scrolls (one notch = `ADVANCED_SCROLL_STEP`), so the log keeps its own wheel.
The canvas is plain Tk, so `apply_theme` paints it (`advanced_canvas` key).
- **Check updates** — a platform-gated button (`update_checker.is_update_check_supported()`
returns `True` on Windows and macOS). On **Windows** the button lives in the
always-visible `button_frame` and downloads/launches the release installer, then
closes the GUI (`_on_download_complete` schedules `_on_close` when
`sys.platform == "win32"`) so the installer can overwrite the running exe. On
**macOS** `layout.py` instead places `check_updates_button` +
`update_status_label` inside `advanced_frame` (under Advanced settings); when a
newer release is found `_on_update_check_complete` uses
`update_checker.build_update_message(version, platform)` to show
`New version {v} is available! Update with: brew upgrade --cask talks-reducer`
plus a Releases-page link, and never wires `_download_and_install_update`
(macOS builds are unsigned and installed via the `popstas/homebrew-apps`
Homebrew tap, so no auto-install). Other platforms create neither widget, so the
status helpers (`_set_update_status*`/`_clear_update_status`, all guarded by
`hasattr(self, "update_status_label")`) stay no-ops.
- **Run as server in tray** — an **Advanced** checkbox bound to
`start_in_server_tray_var` and persisted via `GUIPreferences`
(`start_in_server_tray`, default `False`). Toggling it both switches now and
persists. `GUIPreferences.save()`/`update()` return a bool and `update` rolls
back its in-memory value on a failed write, so `on_start_in_server_tray_change`
aborts the relaunch (and restores the checkbox via `_restore_server_tray_var`)
when persistence fails rather than spawning a process that would cold-start from
a stale `settings.json`. When enabled from a standalone GUI, `_apply_server_tray_toggle` calls
`spawn_detached(build_app_command("server-tray"))` (see `gui/relaunch.py`) and
closes the window; the relaunched process runs `server-tray --with-gui`, putting
the tray + Gradio server on the main thread and the GUI back as a
`--server-managed` child. When disabled from that managed child, it relaunches
`build_app_command("gui")`, best-effort stops the parent tray
(`os.kill(os.getppid(), SIGTERM)` on POSIX; `taskkill /PID <pid> /T /F` on
Windows, all `suppress(Exception)`), and closes. Seeding the var never fires the
action because `start_in_server_tray_var` is created before its `trace_add` is
installed, and a managed child never re-enters server-tray mode when enabling
(no spawn loops). `build_app_command` is
frozen-aware: in a PyInstaller bundle it returns `[sys.executable, *args]`
(e.g. `[exe, "--server", "--with-gui"]`); from source it returns
`[sys.executable, "-m", "talks_reducer.<module>", *args]`, since `-m` execution
is unavailable in the frozen `.app`. On cold start `gui/startup.py:main` honors
the persisted preference — when no `--server`/`--server-managed` flag, no
positional inputs/seeded launch, and `start_in_server_tray` is `True` (missing or
corrupt config treated as `False`), it routes into `server_tray.main(["--with-gui"])`.
The rationale for the tray-as-parent/GUI-as-child split: on macOS pystray's
`icon.run()` and Tkinter's `mainloop()` both require the process main thread and
cannot coexist in one process, so the toggle relaunches the app into whichever
arrangement is requested rather than spawning a tray thread.
- **Server mode (`--server-managed`)** — when the tray launches the GUI it passes
`--server-managed` and `--server-url <local url>`. The window then shows a
**Server:** label near **Mode** with the LAN-reachable address and a
**Connected clients** panel that polls the server's `GET /activity` endpoint
(~5s) and renders recent client requests as `HH:MM:SS  <ip>  <action>`. The
LAN-reachable address comes from `_resolve_host_ip()` in `server.py`, which
prefers a `192.168.x.x` interface address over a VPN tunnel (`10.x`) or
container bridge (`172.16–31.x`); `_iter_interface_ipv4_addresses` enumerates
interfaces, using a Linux `SIOCGIFADDR` fallback since the hostname there often
resolves only to loopback. Both are
hidden in the standalone GUI. While downloading a remote result the GUI shows a
refreshing **Waiting for download…** status during the processing→download gap,
and the download bar advances to 100% only once. While a remote upload or
download is streaming the status appends the live transfer rate (e.g.
`Uploading: 55%, 5.5 MB/s`), computed by `_TransferSpeedTracker` in
`gui/remote.py`.

`service_client.send_video` builds the gradio `Client` with `download_files=False`
(`_build_client`) and streams the single processed file itself
(`_download_filedata`, 1 MiB chunks) — gradio would otherwise auto-download the
same file twice (the `gr.Video` preview and the `gr.File` output). Byte-level
upload/download progress is coalesced to ~10 Hz via `_ThrottledEmitter` so the
per-chunk callbacks don't flood the UI thread. With `vad` on it refuses a server that
would silently ignore it (gradio accepts extra positional arguments and an old endpoint drops
them): `_endpoint_parameter_count` reads `client.view_api(...)["named_endpoints"]["/process_video"]`
and raises `ServerTooOldError` before upload when the endpoint takes fewer parameters than were
submitted; when the endpoint cannot be described it instead requires a `Voice detection (` log line
(`VAD_LOG_MARKER`, seen in any streamed or final log) and raises before the result is written
locally. The server's queue concurrency is
configurable via `--concurrency` (`server_args.py` → `build_interface`), but file
transfers bypass the queue so it only affects concurrent processing.

Progress updates stream into the log panel (`LOG_MIN_LINES` lines requested; it grows with the
window, and shrinks below that only when the window is too short) while the processing runs in
a background thread. Once every queued job succeeds an **Open last output**
button appears so you can jump straight to the exported file in your system
file manager.

The log is a run of per-conversion blocks. `SummaryManager.begin_conversion` writes the
`### Processing <file>: <params>` header (`summaries.format_conversion_header`) *without*
parsing it, then performs the per-file progress reset itself; `append_separator` inserts the
two blank lines before a header only once a previous block exists, and at run start
(`after_any_output=True`) after anything logged since the last separator, so a new run separates
before its `Starting processing…` line even when the previous run never opened a block. A
remote block dumps `Server log:` before its summary, so every block ends with
`format_conversion_summary`
(`Completed:` + `Duration/Time/Size`); remote runs measure both local files with
`measure_media` because the server's Markdown summary rounds to whole percents. The success
status comes from `SummaryManager.finish_run()`, called directly by the local worker and
`remote.process_files_via_server` — it used to be triggered by an `All jobs finished
successfully.` log line, and log wording must not drive state. `CallbackProgressHandle.finish()`
is idempotent because `run_timed_ffmpeg_command` calls it inside its `with` block, which
logged every `<stage> completed` twice.

The GUI stores your last-used Simple mode, Small video, Open after convert, and
theme preferences in a cross-platform configuration file so they persist across
launches.

## Repository Structure

- `talks_reducer/` — Python package that exposes the CLI and reusable pipeline:
  - `cli.py` parses arguments and dispatches to the pipeline.
  - `pipeline.py` orchestrates FFmpeg, audio processing, and temporary assets. The `--fps` cap filter is applied **after** `setpts` (`_speed_filter_graph`) because the `setpts` expression counts *source* frames; GOP sizing and final-encode frame counts use the output rate, while chunking and `samples_per_frame` stay on the source rate. `--1080` rescales only sources taller than 1080 (equal height logs "Keeping original resolution").
  - `audio.py` handles audio validation, volume analysis, and phase vocoder processing. `render_chunk` is the per-chunk unit shared with the worker processes; it copies the samples instead of running the vocoder when the chunk plays at speed 1.0 (the vocoder is an identity transform there, so the STFT round-trip was pure cost in the default configuration).
  - `audio_workers.py` renders phase-vocoder chunks in a `ProcessPoolExecutor`. Threads make the stage *slower* — the vocoder is Python plus small NumPy ops and holds the GIL — so this uses processes, publishes the source audio once through `multiprocessing.shared_memory` rather than pickling every slice, and spawns rather than forks (the GUI and tray own Tk and pystray on the main thread). `audio.PARALLEL_MIN_OUTPUT_SAMPLES` gates it on *estimated output* samples, not input, since a chunk sped up ten times is a tenth of the work. Every pool failure — at startup or mid-run, via a dying worker — logs at debug level and falls back to in-process rendering, so a frozen build that cannot spawn still converts. `launcher.py` calls `multiprocessing.freeze_support()` before anything else because a frozen build re-executes it for every worker.
  - `pipeline.normalize_frame_rate` snaps the probed `avg_frame_rate` with `Fraction.limit_denominator(1001)`. FFmpeg 5.0's concat demuxer (the one the installed Windows build bundles) reports glued 30 fps parts as `130631680/4354391`; written into the `fps=` filter that becomes a rational `hevc_qsv` refuses ("Current frame rate is unsupported"), so every glued QSV run fell back to the CPU. The bound keeps `30000/1001`-style NTSC rates exact.
  - `chunks.py` builds timing metadata and FFmpeg expressions for frame selection. Chunk speed indexes: `0` silent, `1` sounded, `2` removed (`REMOVED_SPEED_INDEX`, infinite speed), `3` long pause (`LONG_PAUSE_SPEED_INDEX`). `apply_long_pauses` runs right after `build_chunks` and **before** `apply_remove_ranges`, merging a silent stretch into one index-3 chunk once it reaches `long_pause_seconds`. It first groups sounded chunks joined by silences shorter than `LONG_PAUSE_SOUND_TOLERANCE_SECONDS` (2 s, capped at `long_pause_seconds`) into clusters (`_sound_clusters`), and a stretch absorbs only a cluster whose whole span is within the tolerance (a notification, a double ding). Measure the cluster, never a single chunk: speech after a long pause is often a run of sub-2 s phrases with short gaps, and a per-chunk check swallowed ~17 s of such speech at ×20 in v1.10.0. A word right next to speech joins the speech's cluster the same way; `pipeline._apply_long_pauses` always logs a `Long pauses:` line, which `service_client.LONG_PAUSE_LOG_MARKER` relies on. With `long_pause_speed` set, `neutral_speeds` is false, so "No speedup" plus long pauses still analyses audio.
  - The `Audio processing:` task counts **chunks**, not samples (`total=len(chunks)`, one unit per chunk). The two chunk kinds stopped costing the same once unit-speed chunks were copied instead of resampled: a copy takes microseconds and the phase vocoder takes everything, so a sample-weighted bar sprinted through ~70% of the samples and then crawled.
  - `vad.py` turns decoded audio into the same per-video-frame boolean mask `chunks.detect_loud_frames` produces, so the pipeline treats either source alike. Audio is downmixed and resampled to 16 kHz in blocks, the engine (`LiteEngine` = `silero-vad-lite`, a regular dependency, imported lazily; `load_engine()` raises `VadUnavailableError` with the install hint — also for a native library that fails to start, `OSError`/`RuntimeError` from the import or constructor, with the original text appended) yields one probability per 512-sample window (the final window zero-padded; the `VadEngine` Protocol exists so tests can inject fakes), and `speech_intervals` applies Silero's hysteresis (close level `max(threshold - 0.15, 0.01)`: without the floor a threshold ≤ 0.15 never ends speech), the minimum pause and speech lengths, then padding and merging before `intervals_to_frame_mask`. `to_mono_16k` downmixes, scales and resamples per 10-second block straight from the source dtype, so the only full-length array is the 16 kHz result (a full-rate float copy cost ~4× the input on long recordings). The pipeline loads the engine (`_load_vad_engine`) before extracting audio, so a missing engine fails at once, and runs it as the `Voice detection:` task between extraction and audio processing and logs `Voice detection ({engine}): {seconds:.1f} s, speech {ratio:.0%} of audio` (`{engine}` is `lite`; the remote fallback check in `service_client.VAD_LOG_MARKER` matches the `Voice detection (` prefix). `talks-reducer.spec` collects `silero_vad_lite`'s `data/` folder (its DLL and ONNX model, invisible to import analysis) and keeps `torch` excluded.
  - `glue.py` concatenates several inputs into one file before the pipeline runs (`--glue`, GUI confirmation). It stream-copies only when `inputs_can_be_copied` reports matching probes — FFmpeg will happily copy parts of different resolutions into a file whose frames change size mid-playback — and otherwise re-encodes through the concat filter, scaling every part to the first one's frame size.
  - `cut_marks.py` owns the remove-range text/JSON formats (`parse_ranges_text`, `format_ranges_text`, `.cuts.json` sidecar I/O via `load_marks`/`save_marks`, `read_marks_file` for `--remove-file`) and the mpv.net launcher (`find_player`, `build_player_command`, `open_player`); the GUI side lives in `gui/cut_marks_ui.py`.
  - `spherical.py` detects 360° metadata (Spherical Mapping + Stereo 3D side data) with a timeout-bounded ffprobe call that never raises, returning `None` for flat videos and for any probe failure. When it finds metadata, glue's copy path and the final encode add `-strict unofficial`, the only way the MOV muxer writes the `sv3d`/`st3d` boxes. On equirectangular sources the pipeline also swaps `scale=-2:H` for `gblur` + `v360` (`spherical_scale_filter`): `scale` drops Spherical Mapping, and so does any filter that changes the frame size before `v360`, which is why the anti-aliasing is a same-size blur (sigma 0.375 × the downscale ratio, skipped under 1.5×) rather than a pre-shrink. Other projections fall back to `scale`, losing the metadata, and log that.
  - `subprocess_utils.py` holds `hidden_subprocess_kwargs()`, which every FFmpeg/ffprobe/PowerShell spawn passes as `**hidden_subprocess_kwargs()` so the windowed Windows build never flashes a console window (`CREATE_NO_WINDOW`, spelled `0x08000000` because the `subprocess` attribute is Windows-only). The flag used to be copied into each call, and the one that missed it flashed a window at the start and end of every conversion; `tests/test_no_console_windows.py` now fails on any `subprocess.run`/`Popen`/`call`/`check_call`/`check_output` call without the helper unless it is in its reasoned `ALLOWED` list.
  - `ffmpeg.py` discovers the FFmpeg binary, detects the hardware encoder per codec (`detect_hardware_backend`: NVENC → AMF → QSV → VideoToolbox, verified by a one-frame trial encode because the bundled build lists every GPU encoder regardless of hardware, cached in `settings.json` under `hardware_backend` for 30 days keyed by the FFmpeg fingerprint; an inconclusive probe — timeout, spawn error, failed encoder listing — is never written to disk and is reused from memory for at most `HARDWARE_INCONCLUSIVE_RETRY_SECONDS` (10 minutes), while a conclusive answer lasts the whole process), and assembles command strings. QSV/AMF arguments live in `_HARDWARE_ENCODER_ARGS`: the QSV `-global_quality` values (hevc 29, av1 31) are calibrated to VMAF ~91 at 720p, the AMF CQP values are provisional and not calibrated (HEVC on the 0–51 QP scale, AV1 on the 0–255 q-index scale), and `_table_encoder_args` drops `-force_key_frames` for QSV because `hevc_qsv` ignores it, leaving `-g`/`-keyint_min`.
  - `gui/progress.py` defines `STAGE_PROGRESS_RANGES` and `map_stage_progress()`, which map each remote pipeline stage onto fixed GUI percentage bands (`Uploading:` 0–5%, `Extracting audio:` 5–10%, `Voice detection:` 10–15%, `Audio processing:` 15–20%, `Generating final` 20–100%). `Voice detection:` takes 5% out of the audio-processing band because it only runs when voice detection is on; a run without it simply skips that band, and the bar never moves backwards because `_set_progress_monotonic` floors it. The widths follow measured stage cost — on real runs the encode is 83–93% of the wall clock — so they were rebalanced when the audio stage got ~20× faster; the 15% the audio band used to hold now empties in a blink and reads as the bar jumping. `TalksReducerGUI.AUDIO_PROCESSING_RATIO` (the synthetic 0–5% timer's pace, ~0.3% of the source duration) is calibrated against the same measurements.
  - `gui/segmented.py` defines `SegmentedChoice`, the button-row control (with an optional custom-value `…` slot) used throughout the Advanced "Basic options" panel in place of `tk.Scale` sliders. It can be locked with `set_enabled(False)` (used for Threshold while Speedup no voice is on); the state is remembered across `set_options` rebuilds.
- `requirements.txt` — Python dependencies for local development.
- `default.nix` — reproducible environment definition for Nix users.
- `CONTRIBUTION.md` — development workflow, formatting expectations, and release checklist.
- `AGENTS.md` — maintainer tips and coding conventions for this repository.
- `.github/workflows/ci.yml` — CI pipeline: tests, builds, releases, and automatic Homebrew tap updates on tagged releases.

## Highlights

- Builds on gegell's classic jumpcutter workflow with more efficient frame and audio processing
- Generates FFmpeg filter graphs instead of writing temporary frames to disk
- Streams audio transformations in memory to avoid slow intermediate files
- Accepts multiple inputs or directories of recordings in a single run
- Provides progress feedback via `tqdm`
- Automatically detects GPU encoders — NVENC on NVIDIA, AMF on AMD and Quick Sync on Intel for HEVC/AV1, VideoToolbox for HEVC on macOS — so you no longer need to pass `--cuda`

## Processing Pipeline

1. Check each input for an audio stream using `ffprobe`. An input without one has no silence to find:
   when `sounded_speed` is not 1 or remove ranges are set, the pipeline synthesises one sounded chunk over
   the trimmed frame count (`chunks.map_chunks_to_output_frames`) and writes the same `setpts` graph as
   the audio path; otherwise it re-encodes at 1x.
2. Extract audio and calculate loudness to identify silent regions.
3. Stretch the non-silent segments with `audiotsm` to maintain speech clarity.
4. Stitch the processed audio and video together with FFmpeg on the detected hardware encoder: NVENC for every codec, AMF or QSV for HEVC and AV1, VideoToolbox for HEVC on macOS. H.264 stays on `libx264` for AMF, QSV and VideoToolbox, where it is both faster and smaller. A failed GPU encode re-runs on the CPU and clears that codec's detection cache.

## GUI Progress Convention

- Update the desktop progress bar through `TalksReducerGUI._set_progress_monotonic()`, which clamps each value against the synchronous `_progress_floor` so the bar never moves backwards (e.g. when the final encode falls back from GPU to CPU and restarts its stage at zero). Call `_reset_progress_baseline()` to re-base the floor for the next file in a batch.
- Never read `progress_var` from a worker thread to compute the next value: it is applied via a queued `root.after` callback and will be stale. `_progress_floor` is the single source of truth.
- Every progress channel — structured `progress.advance`, remote streaming, frame/time encode parsing, log-only `Task: NN%` milestones, and the synthetic audio timer — must route through `_set_progress_monotonic()`.
- **The status text is a separate channel from the bar, and every stage needs a writer.** The bar advances from `_GuiProgressHandle._on_update`; the text does not. A local run's writers are the synthetic fallback timer (`_advance_audio_progress`), the `Task: NN%` log milestones `run_timed_ffmpeg_command` emits every 10%, and `_apply_stage_status` — the local counterpart of `gui/remote.py:_handle_remote_progress`, which coalesces each structured task's own 0–100% to whole percents (the audio stage advances once per chunk). `Audio processing:` has none of the others: it runs no FFmpeg, so it logs no milestones, and opening the stage cancels the timer. Without `_apply_stage_status` the text froze mid-ramp for the whole stage while the bar kept moving.
- **`Voice detection:` is its own stage with its own band, and it cancels the synthetic timer like `Audio processing:` does.** It counts 16 kHz windows (`unit="windows"`), so the bar fills from real work between the extraction ramp and the audio-processing band (`STAGE_PROGRESS_RANGES`: 10–15% and 15–20%). Local (`gui/progress.py`, `summaries.py`) and remote (`gui/remote.py:_handle_remote_progress`) runs both route the stage label through `map_stage_progress`; `_apply_stage_transition` retires the synthetic timer on a `voice detection` prefix just as on `audio processing`, and `_apply_stage_status` writes any structured stage's own percentage generically, so a new stage needs the bar band and the timer-cancel prefix or the frozen-status bug above returns. A run without voice detection never opens the stage, so its band stays empty and the next one starts where the previous ended.
- **The synthetic timer covers extraction, not audio processing, and its label says so.** It starts on the `Extracting audio...` log and is retired by the first real percentage; FFmpeg emits no frame counter for an audio-only output, so extraction reports nothing until it finishes and the ramp is the only feedback there. It used to render `Audio processing: NN%`, which made the real chunk count look like a restart when it took over at 1%. `AUDIO_PROCESSING_RATIO` still paces it against the source duration.
- `gui/taskbar.py` mirrors the bar onto the **Windows** taskbar button via `ITaskbarList3` (pure `ctypes`, no new dependency). `create_taskbar_progress()` returns a null-backed no-op on every other platform and on any COM failure, so call sites need no platform guard. `TaskbarProgress` holds terminal states: `finish()`/`set_error()` set a hold that drops later `set_value()` calls, and only `on_focus()` (bound to `<FocusIn>` on `root`), `begin()`, or `clear()` release it — that hold is what keeps 100% visible until the user returns to the window. Hooks: `_start_run` → `begin()`; `_reset_progress_baseline` → `begin()` (via `_schedule_on_ui_thread`, since it is called from the worker thread and COM lives in the Tk main thread's apartment); `_set_progress`'s updater → `set_value()`; `_set_status` → `_update_taskbar_for_status()` (a focused window → `clear()` outright, otherwise success → `finish()`, `Error` → `set_error()`; `Aborted` always → `clear()`); `_on_close` → `clear()`.
- `_set_status` also calls `_ring_completion_bell()`, which rings Tk's `root.bell()` on a success or `Error` status and stays silent for `Aborted`, for every non-terminal status, and whenever `_is_window_focused()` is true. It is cross-platform (unlike the taskbar) and `suppress(Exception)`-guarded, since a display without a bell raises rather than staying quiet.
- `_is_window_focused()` wraps `root.focus_displayof()` — `None` for another app's window, and it *raises* when the focused window is one Tk cannot name. Both mean "not us", and a raise reports unfocused so an outcome is announced rather than silently swallowed. Both `_update_taskbar_for_status()` and the bell gate on it.
- `TaskbarProgress.clear()` deactivates the indicator rather than merely releasing the hold, and only `begin()` reactivates it. A finished run reports itself as `_set_status("success")` immediately followed by `_set_progress(100)` (`summaries.py`), both queued through `root.after`; without the gate the trailing progress update repaints the bar a focused status just cleared, stranding a 100% indicator forever.

## GUI Layout Convention

- **The GUI test suite runs against hand-written widget stubs (`WidgetStub`/`WidgetFactory` in `tests/test_gui_layout.py`), never real Tk, and those stubs model widget *API calls* but not *geometry*.** Cell occupancy under `columnspan`, slack distribution from `columnconfigure(weight=...)`, and the `TclError` from calling `grid()` on a `pack`-managed widget are all invisible to them. Every layout defect that reached review on the segmented-settings branch was in that one class: two controls landing on the same grid row, a `?` button drifting ~680px right because a `columnspan=2` neighbour absorbed the row's slack, and a status label hidden with the wrong geometry manager. Assume a green suite says nothing about layout; check a real window, and prefer extending `test_basic_options_frame_grid_positions_do_not_collide` (which expands `columnspan`/`rowspan` into per-cell occupancy) over adding another stub assertion.
- **ttk's `TButton` style carries `width: -11`** — a minimum of eleven characters that every
derived style inherits. A one-glyph "?" rendered 89px wide until `HelpLink.TButton` set
`width=0`, and segment buttons were 103px instead of 32px. Any content-width button style in
this project must set `width=0` explicitly.
- **Never mix geometry managers on one widget.** Hide a grid-managed widget with `grid_remove()` and a packed one with `pack_forget()`; the stubs accept either, real Tk raises.
- **A muted colour is not automatically a readable one.** Both palettes in `theme.py` carry the same `accent` (`#2563eb`) so the selected-segment blue is identical in light and dark, and a dedicated `disabled_foreground` (`#6b7280` light, `#9ca3af` dark) that the `Segment`/`CustomSegment` disabled maps use. They used to reuse `border`, which is a *line* colour: at 1.5:1 against the dark surface it left disabled **Remote** unreadable rather than merely dimmed. Pick disabled text from a text ramp, not from the border tone.
- **Before hiding a control, enumerate every path that could still need it.** `update_processing_mode_visibility` hides the Server URL row outside remote mode, but that row holds the only URL entry and the only **Discover** button, and `_update_processing_mode_state` disables **Remote** until a URL exists — hiding it unconditionally made remote mode permanently unreachable on a fresh config. The row therefore also shows whenever `server_url_var` is empty. Two individually reasonable rules produced a deadlock; a hidden control is only safe when some other path can still reveal it.
- **Recompute visibility on the state that owns it, not on every write.** `server_url_var` traces into `_update_processing_mode_state`, so recomputing the row on URL changes hid the field mid-keystroke. `_update_processing_mode_state(update_row=False)` from `on_server_url_change` keeps row visibility a function of the *mode* alone.

## Segmented Control Conventions

Rules for `SegmentedChoice` (`talks_reducer/gui/segmented.py`) and its `layout.add_segmented` wrapper.

- The inline `ttk.Entry` that replaces the `…` button must match that button's width, so committing or cancelling an edit never reflows the row.
- Help and article links belong on the setting's **label**, not as an extra widget in the value row. The value row holds values.
- A choice control sizes itself to its content plus 10px padding rather than a fixed width.
- A control backed by user-authored options (presets) carries a **Custom** entry that selects itself whenever the live values match no stored option — the same reverse-match `presets.match_preset` already drives for the Advanced dropdown.
- `set_value` must clamp to the control's `CustomSpec` bounds. It is the programmatic entry point presets arrive through, and an unclamped value silently diverges from what the buttons display and from what gets persisted.
- `set_value` deliberately does **not** fire `on_change`; `layout.add_segmented`'s `apply_and_persist` wrapper restores the persistence half at the integration layer. Keep that split — firing `on_change` from `set_value` would re-enter through the variable trace.

