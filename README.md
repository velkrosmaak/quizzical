# 🎬 Modern Python Flask Quiz Show System

A TV-style quiz show web presentation platform designed for quizmasters and audience displays.

## 🌟 Highlights

- **Full-Screen Slide Presentation (`/`)**:
  - Immersive cinema-grade typography and glassmorphic question containers.
  - Smooth animated transitions between questions.
  - **Top Bar Alignment**: The round's logo image, round title badge, and question number info are arranged on a single sleek line aligned to the very top of the display, moving the question card and answer card up for maximum vertical readability and impact.
  - **🎬 Round Title Slides**:
    - Automatically presented between rounds with an expansive glassmorphic announcement card.
    - Prominently showcases the round's custom logo, round title, round number badge, total question count, and glowing theme accent line against the round's full-bleed background image.
    - Seamlessly transitions to Question 1 of the round upon advancing.
  - **Dynamic Round Theming**: Custom background color, accent glow color, text color, uploaded background image, and large round logo for every round.
  - All subsequent questions in a round inherit the round's branding and styling.
  - **Fancy Answer Reveals**: A short drumroll plays first, followed by a high-impact entrance animation, glowing shimmer bar, and celebratory golden confetti particle burst.
  - **Configurable Standby Screen**: Show a custom large event/show logo, background image, title, and welcome/instruction message.
  - **🏆 Final Quiz Results & Full Bar Chart**:
    - Automatic transition to the Grand Finale Results Screen at the end of the quiz (or triggered manually anytime via `🏁 Final Results` in the Quizmaster UI).
    - Full-width vertical animated bar chart displaying every team's final score with gold, silver, bronze medals and percentage tracks.
    - Winner celebration banner and crowning announcement.
    - Complete quiz statistics sidebar: Final Standings podium, Quiz Summary (total rounds, questions, teams), Points Breakdown per round, and **Best Round per Team**.
  - **🎄 Christmas Mode**:
    - Realistic semitransparent falling snowflake physics with randomized depth tiers (foreground crystals, midground flakes, and drifting background snow), gentle wind oscillations, and variable rotation.
    - Festive vector corner decorations on question screens: decorated Christmas tree with lights, stack of wrapped presents with ribbons, cascading holly & garland with red berries, and hanging ornaments / baubles.

- **Quizmaster Control Center (`/quizmaster`)**:
  - **Live Show Controller**:
    - Current question & answer view (master view always reveals answer to the host).
    - **Reveal Answer Button**: Triggers a drumroll then the fancy reveal animation on the participant screen in real-time.
    - **Next & Previous Navigation**: Move forward or back through questions, round title slides, and rounds seamlessly with dedicated `Next Question ➔` and `⬅ Previous` buttons. Advancing past the final question of the quiz seamlessly triggers the Final Results screen.
    - **Keyboard Shortcuts**: `Space` reveals/hides the answer, `,` goes back, `.` goes forward, and the number row (`1`–`9`, `0` for the tenth team) adds one point to the team shown in that position on the quizmaster screen. Teams stay in their configured order; shortcuts are ignored while typing or when a modal is open.
    - **Pre-flight Sound Check**: Open the participant display, click it once to unlock audio, then use `Test Jingle`, `Test Drumroll`, or `Test Points` to send a sound plus confirmation banner to that display before the show.
    - **🏁 Final Results Button**: Toggle the final scoreboard and statistics screen on and off at any point during or after the quiz.
    - **Direct Title Slide & Question Jump**: Click `🎬 Title Slide` on any round card to preview or show that round's title slide directly, or click "Show This" on any question to jump to it immediately.
    - **Live Display Mini-Preview**: Real-time mirror of what participants currently see (including round title slides, leaderboard charts, and final results).
    - **🎄 Christmas Flag Toggle**: One-click button in the header that activates/deactivates the falling snow and corner decorations instantly across screens.
  - **⚙️ Standby Screen Configuration**:
    - Customize the standby title, welcome subtitle, and upload or remove the standby logo or background image.
  - **Complete Round & Question Management**:
    - Add, edit, and delete rounds with custom color palettes (color picker for Background, Accent, Text).
    - Upload background images and large round logos.
    - Add, edit, and remove questions and answers per round.
    - **💷 Price Is Right questions**: upload a product image, add a description and price, and choose the `Price Is Right` question type. The display shows `£???` until reveal, then rolls random digits in time with the drumroll before settling on the actual price.
    - **📥 CSV Question Import**:
      - Click **📥 Import CSV** on any round to batch-load questions.
      - Supports uploading `.csv` files or directly pasting raw CSV text.
      - Expected format: `question,answer` columns (handles quotes, commas, multiline answers, and BOM headers).
      - Options to append to existing questions or replace the round's questions.
  - **👥 Teams & Live Scoreboard**:
    - Create, edit, and remove teams with custom team names and distinct team bar colors (preset palette or custom color picker).
    - Quick score buttons on the dashboard: `+1`, `+5`, and `-1` point controls.
    - Compact quick-score chip strip inside the Live Control Card for instant point awarding while presenting.
    - Reset all team scores back to 0 with a single click.
    - Teams, names, colours, and scores are saved automatically and survive restarts.
  - **📊 Reveal Mode & 30% Width Vertical Bar Chart**:
    - Toggle **Reveal Mode** from the header or the live control card.
    - When any team has points and Reveal Mode is active (or an answer is revealed), the participant display transforms into a widescreen split layout:
      - **Left 70% box**: Displays the current question and answer card in a large, prominent format.
      - **Right 30% box**: Displays a live animated **vertical bar chart**, with each team's custom color, upward-filling height animation, score tag at the top, and rank badge (#1, #2, #3) with team name at the bottom.

## 🚀 Getting Started

### 1. Set Up Environment & Install Dependencies

```bash
# Create and activate virtual environment
python3 -m venv .venv
source .venv/bin/activate

# Install requirements
pip install -r requirements.txt
```

### 2. Start the Application

```bash
python3 app.py
```

The server runs on **http://localhost:5000**. Debug mode is off by default so the app cannot restart itself mid-show; enable it for development with `QUIZ_DEBUG=1 python3 app.py`.

Rounds, questions, standby settings, teams, and scores are saved to `quiz.db` and survive restarts. The current slide is not saved — after an unexpected restart, return the participant screen to the right question with the quizmaster controls. Use `QUIZ_DB_PATH` to point at a different database file.

### 3. Usage During a Quiz Show

- **Participant Screen (Projector / TV)**: Open `http://localhost:5000/` and press `F11` (or Cmd+Ctrl+F on Mac) for borderless fullscreen.
- **Quizmaster Control Panel (Host Laptop / Tablet)**: Open `http://localhost:5000/quizmaster`.

## 🔌 Home Assistant Integration

Settings live in `config.json` at the project root (override with `QUIZ_CONFIG_PATH`). Copy `config.example.json` to `config.json` and fill in your values; `config.json` is gitignored because it can contain a Home Assistant token. No Home Assistant calls are made until both `url` and `token` are filled in.

```json
{
  "home_assistant": {
    "url": "http://homeassistant.local:8123",
    "token": "YOUR_LONG_LIVED_ACCESS_TOKEN",
    "timeout_seconds": 2
  },
  "scripts": {
    "new_round": "script.christmas_quiz_new_round",
    "green": "script.christmas_quiz_green",
    "red": "script.christmas_quiz_red"
  },
  "events": {
    "round_title": "new_round"
  }
}
```

- `scripts` holds the script entity ids, keyed by a friendly name. Anywhere a script is referenced you can use either one of these keys or a full entity id such as `script.christmas_quiz_green`.
- `events` maps an event name to a script key (or full entity id). `round_title` fires whenever a round title slide is shown: advancing into a new round, going back to a title slide, or clicking `🎬 Title Slide`. See `trigger_event(...)` in `app.py` to hook additional events.
- `timeout_seconds` is the maximum time to wait for Home Assistant (default `2`). Failed calls are logged and never block or stop the quiz.

The Live Control Card on the quizmaster screen has large **Green** and **Red** buttons that call the `green` and `red` scripts via `POST /api/ha/script/green` and `POST /api/ha/script/red`.
