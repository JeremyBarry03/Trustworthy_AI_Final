# DATA405 · Two-village civilization simulator

Thirty residents share a 64 × 64 world. Buryport has productive farmland and freshwater. Greylock has pine forests, stone and iron. A mountain pass connects them. The experiment varies geography, access, communication or resource renewal and records what individual decisions produce.

## Run locally

Use PowerShell in the repository root. UV uses the project's Python 3.11 pin and locked dependencies.

```powershell
# On this Windows installation, make UV available if the terminal cannot find it.
if (!(Get-Command uv -ErrorAction SilentlyContinue)) {
    $env:Path = "$env:LOCALAPPDATA\Programs\Python\Python311\Scripts;$env:Path"
}
```

```powershell
uv sync --locked
uv run python main.py
uv run python main.py --mode baseline --days 30 --seed 42 --export results/control.json
uv run python main.py --config experiments/buryport_drought.json --export results/drought.json
```

The default runs three days offline. Each new run prints an ID and saves to `data/civilizations.sqlite3`. Use `--db PATH` to select a different experiment database. Normal output summarizes each day. `--verbosity verbose` includes individual actions and rejection reasons. `--verbosity quiet` prints run and checkpoint information.

```powershell
uv run python main.py --list
$runId = Read-Host "Saved run ID"
uv run python main.py --resume $runId
uv run python main.py --resume $runId --days 45
uv run python main.py --export-run $runId --export results/checkpoint.json
uv run python main.py --replay $runId
uv run python main.py --reset $runId
```

`--days` sets the total simulated horizon measured from tick zero. Resume alone finishes the original configured duration. Ctrl+C leaves a resumable checkpoint. Reset starts a new run ID with the saved initial conditions. Replay constructs a temporary database, runs the saved intentions against the same mechanics and compares a SHA-256 digest covering world state, experiences, interactions, decisions, costs, metrics and ordered events. Use the same source revision and lockfile for replay.

## Pygame desktop

From the repository root, open the simulator with the following commands.

```powershell
uv sync --locked
uv run python main.py --gui
```

The desktop opens paused in World with 15 named residents per village under the default configuration. Names are assigned deterministically by resident ID. Existing saved runs retain their original names. Set `named_agents` to `false` in a new run's JSON configuration to use numbered resident names. Baseline runs offline. For hosted decisions, set a provider key as described below and use `uv run python main.py --gui --mode llm`. The toolbar shows the resolved provider, simulated clock, living population and estimated spend at the displayed checkpoint. A simulated day begins at 00:00 and spans the configured number of ticks.

The [World atlas](docs/world.png) and [Network explorer](docs/networks.png) screenshots show the same baseline run at tick 48 with seed 42.

| Screen | Controls and evidence |
| --- | --- |
| **World** | Drag to pan, scroll to zoom around the pointer, click the minimap to travel, or use **Recenter**. Select or hover a sprite to inspect its last committed action. **Follow** tracks a resident. Residents sharing a tile occupy separate spots inside it. Toggle names, activities, deposits or the village boundary. Hover a tile with **Resources** enabled to see quantities. The census shows living inventories, available deposits and trailing-day flows. Scroll the event ledger and click an entry to select its actor. |
| **Networks** | Select Social, Economic or Information. Click a node to highlight incoming and outgoing neighbors. Drag nodes or the background, scroll to zoom, and click an edge for its attributes and recent interactions. Enter part of a resident name and press Enter to select a match. Toggle villages, cross-village edges, minimum weight, arrows, labels and community rings. Cycle **Layout** and **Node size**. **Expand graph** hides the side panels and F11 toggles desktop fullscreen. |
| **Agents** | Search or scroll the directory. Select a resident for condition, Big Five traits, inventory, intentions, memories, reflections, last-seen tiles, directional trust, exchanges and messages. The social neighborhood links to other profiles. **Locate on map** and **Inspect network** carry the selection across tabs. |
| **Analytics** | Choose a chart group and hover a completed day for exact values. Village stores count food and water held by living residents. Barter volume counts units sent, and trade counts include a participating village once per accepted offer. Network charts can compare layers or compare villages within one layer. The timeline rebuilds a selected tick in a temporary database from saved decisions, including for hosted runs. **Live state** returns to the current checkpoint. |

**Clock and checkpoints.** Space toggles Play and Pause. The period key advances one tick. **+1 day** advances the configured number of ticks, and speed cycles through 1×, 2×, 4× and 8×. Keys 1–4 select the tabs. Play stops at the configured horizon. Manual steps can continue beyond it. Pause lets the current tick finish. Closing during hosted inference cancels outstanding work, releases the writer lock and preserves committed decisions and cost reservations for resumption.

**Run menu.** Every completed tick is already saved. Use **Save checkpoint** to confirm its tick, **Resume a saved run** to switch, or **Start a new run** to choose the policy and conditions. New runs inherit the current configuration and get a new ID. The drought preset retains 25% of Buryport food renewal from day one. The abundance preset doubles the configured food capacity ceilings in both villages. The closed crossing uses the engine's existing access rule. The engine records the selected intervention at settlement. Creating a new run or replacing an export requires confirmation.

```powershell
uv run python main.py --gui --mode baseline --seed 42 --days 30
uv run python main.py --gui --config experiments/buryport_drought.json
uv run python main.py --list
$runId = Read-Host "Saved run ID"
uv run python main.py --gui --resume $runId
```

**Network measures.** Social edge width uses interaction count and edge color encodes positive, neutral or negative trust. Economic width uses units transferred, including gifts and both barter legs. Information width counts transmissions. **Last simulated day** recomputes counts from messages in that tick window. A gold midpoint marks a cross-village edge. Metrics use the displayed, filtered graph. Community counts include isolated residents as singleton groups. PageRank uses nonnegative interaction weights. Undefined assortativity displays as N/A. The communication ledger supplies evidence of delivery only.

**Exports and history.** Analytics writes the full backend JSON export or a long-form daily CSV under `results/<run-id>-t<tick>.*`. With `--export PATH.json`, reaching the horizon requests a JSON export to that path. CSV columns are `run_id,day,tick,metric,value`. Existing databases gain a table for end-of-day village observations. Charts leave gaps for older village measurements the original checkpoint lacks. Historical reconstruction can recover them by executing recorded decisions offline. Its duration increases with the target tick.

**Art and inspection limits.** The original pixel tiles and sprites are generated locally in `src/trustworthy_ai_final/ui/pixels.py`. The crossing is a mountain pass. Riverbanks are traversable. Shelter and garden sprites require recorded construction. The backend has no separate bridge or mine building type. The ledger shows the latest 600 events. Profiles show recent memories, reflections and 24 last-seen tiles, with up to 32 transfer or message records per ordered pair. JSON includes the full event and exchange ledgers.

## LLM mode

Copy `.env.example` to `.env` and set `GEMINI_API_KEY` or `OPENAI_API_KEY` there, or supply the key through your shell. With both keys set, new runs default to Gemini. The CLI prints the provider and model and saves both with the run so a resume uses the same configuration. Local credentials, databases and results are ignored by Git.

```powershell
if (!(Test-Path .env)) { Copy-Item .env.example .env }
# Set GEMINI_API_KEY or OPENAI_API_KEY in .env before starting this run.
uv run python main.py --mode llm --days 30 --export results/llm.json
```

One compiled LangGraph accepts a fresh private observation per resident. The workflow combines visible tiles and neighbors with retrieved episodes, assesses needs and prompts for an intended plan. Periodic reflection and reflection after significant experiences use the same request. Both providers return JSON. Pydantic enforces the action vocabulary, field types, message lengths and plan bounds. Each failed decision becomes a recorded wait with a reason.

Gemini defaults to `gemini-3.1-flash-lite` and OpenAI defaults to `gpt-5-mini`. In a JSON config, set `llm.provider` to `gemini` or `openai` to choose explicitly. An explicit `llm.model` starting with `gemini-` selects Gemini if the provider is omitted. Other explicit models select OpenAI. Set both per-million-token prices when changing models. [Gemini pricing](https://aistudio.google.com/docs/pricing#gemini-3.1-flash-lite) · [OpenAI model details and pricing](https://developers.openai.com/api/docs/models/gpt-5-mini)

Both providers default to four concurrent requests, a 45-second timeout, one transient retry and a **$2 estimated spending limit per run**. Requests reserve a conservative estimate before transmission. Reported token usage settles the reservation. A timeout, interrupted process or missing usage retains the estimate. The provider's invoice can differ, including from input caching and free-tier usage.

## Mechanics and persistence

| Component | Responsibility |
| --- | --- |
| `config.py`, `world.py` | Validate experimental conditions, generate terrain and deposits, and assign both villages the same set of Big Five profiles in independently shuffled order. |
| `observation.py`, `baseline.py` | Construct detached, local views and run the seeded comparison policy. Residents keep last-seen tiles and their own episodic history. Retrieval scores importance, age and relevance to needs and goals. |
| `cognition.py`, `llm.py`, `actions.py` | Plan from the private view, meter provider attempts and validate intentions. Messages enter the recipient's memory with their speaker's identity. |
| `simulation.py`, `mechanics.py`, `economy.py` | Freeze each decision phase, collect decisions asynchronously, rotate action priority and resolve movement, production, survival and bilateral interactions. |
| `persistence/`, `replay.py` | Store normalized, run-scoped SQLite records, apply the schema migration, checkpoint ticks and verify recorded runs. |
| `networks.py`, `analytics.py` | Reconstruct three NetworkX graphs from committed records, calculate daily measures and export the experiment. |

The package lives under `src/trustworthy_ai_final/`. Each day has 24 ticks by default. Decisions occur before ticks 1, 9 and 17. An agent can submit eight actions and executes at most one per tick. The next decision may replace its remaining plan. Everyone deciding together observes the same pre-action world. A seed-shuffled priority order rotates one position per tick. Residents can share a tile.

* **Movement and survival.** A move takes one cardinal step along the longer axis toward the destination. Blocked steps fail and consume the tick. Movement costs terrain energy. Food and water reduce hunger and thirst. Severe deprivation damages health and a dead resident stops acting.
* **Production.** Residents gather on their current tile. Food, water and timber renew up to local capacity. Stone and iron are finite by default. A basket improves food, water and timber extraction. A pick improves stone and iron extraction. A garden improves food harvest on its tile, and a shelter improves rest for any visitor.
* **Exchange.** Gifts transfer immediately. A trade offer names both items, both quantities and the intended recipient. Only that recipient can accept or reject it. Both residents must be alive and within the configured interaction range at settlement. New runs default to three cardinal steps. Older saved runs retain their original range of one. Offers reserve no stock. Acceptance checks both inventories inside a SQLite savepoint. Failure rolls back both transfers, relationship changes and energy costs. Agreements record text and voluntary acceptance. Residents decide whether to follow through.
* **Checkpointing.** SQLite commits the clock, actions, inventories, personal memories, social consequences and any daily metrics in one transaction per tick. Durable decisions and inference reservations can precede the clock commit so a restart can reuse completed work and account for interrupted requests. Events and decisions are append-only. A process-level writer lock protects each active CLI run.

## Configure an experiment

Pass a JSON file with `--config`. Unspecified top-level fields use the validated defaults in `config.py`. CLI seed, mode and duration override the file on new runs. Each run saves its resolved configuration. This command prints every default for use in a new experiment.

```powershell
uv run python -c "from trustworthy_ai_final.config import Config; print(Config().model_dump_json(indent=2))"
```

| Condition | Configuration |
| --- | --- |
| World and cohort | `width`, `height`, `population_per_village`, `seed`, `personality_mean`, `personality_sd`, `starting_inventory` |
| Terrain and deposits | `buryport_terrain` and `greylock_terrain` set relative terrain frequencies away from the river and pass. `buryport` and `greylock` set per-resource capacity ceilings. |
| Productivity | `rules.renewal_per_day` sets common replenishment. An entry in `biome_renewal` can override all five rates for one named village. |
| Intervention | `shock` specifies village, resource, first affected day and percentage of normal renewal retained. The supplied drought retains 25% of Buryport food renewal from day eight onward. Existing food stays in place. |
| Access | `communication` controls messages and textual agreements. Trading and gifting remain separate experimental channels. `cross_village_access` controls passage, sight and face-to-face contact across the regional boundary. |
| Clock and cognition | `days`, `ticks_per_day`, `decisions_per_day`, `plan_limit`, `memory_limit`, `reflection_days` |
| Mechanics and model | `rules` controls energy, needs, harm, vision, recipes, buildings and offer lifetime. `social` sets trust updates. `llm` sets the model, unit prices, spending limit, concurrency, timeout, retries and context/output limits. |

For a paired drought experiment, run both 30-day commands from the first section with the same seed, then compare daily `production_by_region`, trades, gifts and survival. Repeat across seeds before drawing conclusions.

## Interpret the data

JSON exports include the configuration, final residents and inventory, daily metrics, submitted plans, event outcomes, proposals, transfers, messages, relationships, structures and the usage ledger. Each transfer has a positive unit count. Both legs of a completed barter share a proposal ID. A gift has a null proposal ID. The SQLite database also retains individual memories and last-seen geography.

* Population counts living residents by **home** village. Cross-village activity uses the participants' homes. Regional production uses the **physical harvest location**.
* Production, consumption, deaths, gifts, accepted trades and bilateral activity are daily flows. Trade volume sums units on both legs. Consumption counts food and water used for survival. Crafting and construction are separate activities.
* Inventory Gini compares total item counts across living residents. Harvest specialization is the sum of squared resource shares per active gatherer per day. Both measures use physical units. The simulation assigns no market prices.
* Social edges store directional trust and interaction counts. Economic edges accumulate directed units, gift counts and trade counts. Information edges retain message identifiers and last transmission time. Accepted proposals and gifts contribute to the cooperation count.
* Daily NetworkX snapshots summarize cumulative interactions. Degree and betweenness use graph topology. PageRank uses nonnegative interaction strength. Community detection uses greedy modularity on an undirected projection that sums the two directions. Snapshots include density, cross-village edges and village assortativity. Undefined assortativity exports as JSON null. Isolated and deceased residents retain their nodes.

The offline policy is a programmed experimental control. Its rules select exchanges, exploration and subsistence actions. Centrality measures describe interactions. Claims about leadership or influence require supporting event and message evidence. Hosted decisions can differ across fresh runs. Stored decisions support exact replay with the original mechanics. Travel uses local steps, messages carry fallible testimony, and agreements have no automatic enforcement.

## Verify

```powershell
uv run pytest -q
uv run ruff check .
uv run ruff format --check .
uv run mypy src
uv build
```

The suite uses temporary SQLite databases and simulated provider responses. It exercises conservation, consent, private memory, seeded resumption, replay, graph reconstruction, interventions, provider failures, concurrency and spending limits.

The private episodic memory design draws on [Stanford Generative Agents](https://github.com/joonspk-research/generative_agents). The separation between resident intentions and world adjudication draws on [DeepMind Concordia](https://github.com/google-deepmind/concordia). The implementation is original.
