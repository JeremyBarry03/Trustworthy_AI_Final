<<<<<<< HEAD
# Can AI neighbors rely on each other?
=======
# DATA405 · 				Can AI Neighbors Rely On Each Other?
>>>>>>> 47f4f3522ee1f6fc959522f9da54980c9a6ff365

**This project explores how cooperation emerges among autonomous agents with different personalities and ambitions. Thirty residents start in two villages connected by a mountain pass. Buryport has productive farmland and freshwater, while Greylock has timber, stone, and iron. Residents can gather supplies, barter, buy and sell goods, give gifts, organize meetings, and start families.

LangGraph coordinates each resident's decisions. The simulator records what agents do, from proposing trades to actually transferring supplies. The paper follows a 30-day Claude Sonnet run and a 120-day Claude Haiku run to examine how agents coordinate and whether their exchanges get resources to residents who need them. [Selected figures from the paper](#figures-from-the-paper) appear below.

## Quick start

Install [uv](https://docs.astral.sh/uv/getting-started/installation/). In PowerShell, clone the repository and enter the folder containing `main.py` and `pyproject.toml`. If you already downloaded the project, `cd` to that folder and start with `uv sync --locked`.

```powershell
git clone https://github.com/JeremyBarry03/Trustworthy_AI_Final.git
cd Trustworthy_AI_Final
uv sync --locked
```

Hosted mode currently supports only Gemini, OpenAI, and Anthropic (Claude).

| Provider | `--llm-provider` value | API key variable |
| --- | --- | --- |
| Gemini | `gemini` | `GEMINI_API_KEY` |
| OpenAI | `openai` | `OPENAI_API_KEY` |
| Anthropic (Claude) | `anthropic` | `ANTHROPIC_API_KEY` |

Create `.env` in the repo root using the template, then fill in the key for your chosen provider.

Alternatively, set the key for your current terminal session. This example uses PowerShell 7. The terminal variable takes priority over `.env`.

```powershell
$env:GEMINI_API_KEY = Read-Host "Gemini API key" -MaskInput
```

Launch with the matching provider value. This example uses Gemini. Press **Play** to start the simulation, or omit `--gui` to run it in the terminal.

```powershell
uv run python main.py --gui --mode llm --llm-provider gemini --days 30
```

![World atlas with Buryport, Greylock, the mountain pass, and the village census](assets/world.png)

## Saved checkpoints

Each terminal run prints an ID and saves to `data/civilizations.sqlite3`. Use `--db PATH` to select a different database. `--verbosity verbose` includes individual actions and rejection reasons. `--verbosity quiet` prints run and checkpoint information.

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

The desktop opens paused in World with 15 named residents per village under the default configuration. Names are assigned deterministically by resident ID. Existing saved runs retain their original names. Set `named_agents` to `false` in a new run's JSON configuration to use numbered resident names. The toolbar shows the resolved provider, simulated clock, living population and estimated spend at the displayed checkpoint. A simulated day begins at 00:00 and spans the configured number of ticks.

New runs give residents the coordinates of both village centers and a shared meeting place on the existing mountain pass. The World view labels that location. Residents may choose whether to visit or arrange a meeting. The crossing setting remains authoritative and is included in their shared geography. Set `shared_geography` to `false` in a new configuration to omit this information. Existing checkpoints retain their original knowledge.

| Screen | Controls and evidence |
| --- | --- |
| **World** | Drag to pan, scroll to zoom around the pointer, click the minimap to travel, or use **Recenter**. Select or hover a sprite to inspect its last committed action. **Follow** tracks a resident. Residents sharing a tile occupy separate spots inside it. Toggle names, activities, deposits or the village boundary. Hover a tile with **Resources** enabled to see quantities. The census shows living inventories, available deposits and trailing-day flows. Scroll the event ledger and click an entry to select its actor. |
| **Networks** | Select Social, Economic or Information. Click a node to highlight incoming and outgoing neighbors. Drag nodes or the background, scroll to zoom, and click an edge for its attributes and recent interactions. Enter part of a resident name and press Enter to select a match. Toggle villages, cross-village edges, minimum weight, arrows, labels and community rings. Cycle **Layout** and **Node size**. **Expand graph** hides the side panels and F11 toggles desktop fullscreen. |
| **Agents** | Search or scroll the directory. Select a resident for condition, Big Five traits, inventory, intentions, memories, reflections, last-seen tiles, directional trust, exchanges and messages. The social neighborhood links to other profiles. **Locate on map** and **Inspect network** carry the selection across tabs. |
| **Analytics** | Choose a chart group and hover a completed day for exact values. Village stores count food and water held by living residents. Barter volume counts units sent, and trade counts include a participating village once per accepted offer. Network charts can compare layers or compare villages within one layer. The timeline rebuilds a selected tick in a temporary database from saved decisions, including for hosted runs. **Live state** returns to the current checkpoint. |

**Clock and checkpoints.** Space toggles Play and Pause. The period key advances one tick. **+1 day** advances the configured number of ticks, and speed cycles through 1×, 2×, 4× and 8×. Keys 1–4 select the tabs. Play stops at the configured horizon. Manual steps can continue beyond it. Pause lets the current tick finish. Closing during hosted inference cancels outstanding work, releases the writer lock and preserves committed decisions and cost reservations for resumption.

**Run menu.** Every completed tick is already saved. Use **Save checkpoint** to confirm its tick, **Resume a saved run** to switch, or **Start a new run** to choose the policy and conditions. New runs inherit the current configuration and get a new ID. The drought preset retains 25% of Buryport food renewal from day one. The abundance preset doubles the configured food capacity ceilings in both villages. The closed crossing uses the engine's existing access rule. The engine records the selected intervention at settlement. Creating a new run or replacing an export requires confirmation.

```powershell
uv run python main.py --list
$runId = Read-Host "Saved run ID"
uv run python main.py --gui --resume $runId
```

**Network measures.** Social edge width uses interaction count and edge color encodes positive, neutral or negative trust. Economic width uses units transferred, including gifts and both barter legs. Information width counts transmissions. **Last simulated day** recomputes counts from messages in that tick window. A gold midpoint marks a cross-village edge. Metrics use the displayed, filtered graph. Community counts include isolated residents as singleton groups. PageRank uses nonnegative interaction weights. Undefined assortativity displays as N/A. The communication ledger supplies evidence of delivery only.

![Network Explorer showing resident connections grouped by village, with filters and network metrics](assets/networks.png)

**Exports and history.** Use **Export Recap** in the Run menu or Analytics to save a readable timeline through the current checkpoint to `results/<run-id>-t<tick>-recap.txt`. It includes daily totals and selected events such as completed barters with quantities, village crossings, messages, meetings, agreements, construction and deaths. Analytics also writes the full backend JSON export or a long-form daily CSV under `results/<run-id>-t<tick>.*`. With `--export PATH.json`, reaching the horizon requests a JSON export to that path. CSV columns are `run_id,day,tick,metric,value`. Existing databases gain a table for end-of-day village observations. Charts leave gaps for older village measurements the original checkpoint lacks. Historical reconstruction can recover them by replaying recorded decisions. Its duration increases with the target tick.

**Art and inspection limits.** The original pixel tiles and sprites are generated locally in `src/trustworthy_ai_final/ui/pixels.py`. The crossing is a mountain pass. Riverbanks are traversable. Shelter and garden sprites require recorded construction. The backend has no separate bridge or mine building type. The ledger shows the latest 600 events. Profiles show recent memories, reflections and 24 last-seen tiles, with up to 32 transfer or message records per ordered pair. JSON includes the full event and exchange ledgers.

## LLM mode

In the desktop app, open **Run menu → Start a new run**, choose **LLM**, then select your provider. A single configured key can be selected automatically. With several keys, the desktop shows a picker if no provider or model was specified. For terminal runs with several keys, pass `--llm-provider` or specify a model in the configuration. Saved runs keep the original provider and model. The `.env` file and local databases are ignored by Git.

One compiled LangGraph accepts a fresh private observation per resident. The workflow combines visible tiles and neighbors with retrieved episodes, assesses needs and prompts for an intended plan. Periodic reflection and reflection after significant experiences use the same request. OpenAI and Gemini receive a JSON schema derived from the plan model. Claude receives a JSON-only instruction because its grammar compiler rejects the full action schema. Pydantic validates every reply, including action counts and field lengths. The app also accepts otherwise valid JSON wrapped in a Markdown code fence. After five consecutive invalid replies or failed requests, the run finishes its in-flight batch, skips the remaining calls for that tick, and pauses. The terminal log reports validation error types, provider error classes, and HTTP status codes when available. A subsequent Play, Step, or terminal resume clears the failure streak.

New LLM runs default to adaptive planning and a survival fallback. In adaptive mode, a rejected action clears the rest of that plan. Residents with no remaining actions can use available decision slots earlier, and the next prompt includes the latest action failure and a snapshot of reachable neighbors' supplies and urgent needs. The daily ceiling on both decisions and provider attempts is the starting population multiplied by `decisions_per_day`. Retries count toward provider attempts. With the defaults, that is 90 attempts per simulated day.

The survival fallback lets an idle resident eat or drink from their own inventory if the need would reach the harm threshold that tick. It uses the resident's action for that tick. To turn either feature off, set `llm.adaptive_planning` or `llm.survival_fallback` to `false` in a JSON configuration. Older checkpoints retain their fixed decision schedule and original idle behavior for replay. Start a fresh run from the command line to use the new defaults.

Anthropic defaults to `claude-haiku-5-5`, Gemini to `gemini-3.1-flash-lite`, and OpenAI to `gpt-5-mini`. In a JSON config, set `llm.provider` to `anthropic`, `gemini` or `openai` to choose explicitly. An explicit `llm.model` starting with `claude-` or `gemini-` selects the matching provider if the provider is omitted. Other explicit models select OpenAI. Set both per-million-token prices when changing models. [Claude Haiku pricing](https://platform.claude.com/docs/en/models/haiku-5-5/overview) · [Gemini pricing](https://aistudio.google.com/docs/pricing#gemini-3.1-flash-lite) · [OpenAI model details and pricing](https://developers.openai.com/api/docs/models/gpt-5-mini)

All providers default to four concurrent requests, a 45-second timeout and one transient retry. New runs have no spending limit unless you set `llm.budget_usd` to a dollar amount. To remove the limit on a saved run, close that run and execute `uv run python main.py --remove-budget-limit RUN_ID`. This updates the saved setting without advancing the simulation or making API calls. Requests record a conservative estimate before transmission. Reported token usage settles the estimate. A timeout, interrupted process or missing usage retains the estimate. The provider's invoice can differ, including from input caching and free-tier usage.

## Mechanics and persistence

| Component | Responsibility |
| --- | --- |
| `config.py`, `world.py` | Validate experimental conditions, generate terrain and deposits, and assign both villages the same set of Big Five profiles in independently shuffled order. |
| `observation.py` | Construct detached, local views. Residents keep last-seen tiles and their own episodic history. Retrieval scores importance, age and relevance to needs and goals. |
| `cognition.py`, `llm.py`, `actions.py` | Plan from the private view, meter provider attempts and validate intentions. Messages enter the recipient's memory with their speaker's identity. |
| `simulation.py`, `mechanics.py`, `economy.py` | Freeze each decision phase, collect decisions asynchronously, rotate action priority and resolve movement, production, survival and bilateral interactions. |
| `persistence/`, `replay.py` | Store normalized, run-scoped SQLite records, apply the schema migration, checkpoint ticks and verify recorded runs. |
| `networks.py`, `analytics.py` | Reconstruct three NetworkX graphs from committed records, calculate daily measures and export the experiment. |

The package lives under `src/trustworthy_ai_final/`. Each day has 24 ticks by default. Decisions occur before ticks 1, 9 and 17. An agent can submit eight actions and executes at most one per tick. The next decision may replace its remaining plan. Everyone deciding together observes the same pre-action world. A seed-shuffled priority order rotates one position per tick. Residents can share a tile.

* **Movement and survival.** Each move takes one cardinal step. Cross-village moves route through the mountain pass when it is open. Movement costs terrain energy. In new runs, residents use one food and one water from their own inventory at the end of each simulated day, unless they already consumed that resource that day. Each missed ration adds one day of shortage for that resource. A missed ration beyond the seven-day grace period costs health. Meeting a need reduces its shortage by one day. Meeting both needs restores health. Saved runs created before household mechanics retain their original survival rules.
* **Trade and ambitions.** Buryport has rich food and water deposits and no native iron by default. Gathering water on a Buryport riverbank yields up to six units per action, or eight with a basket, subject to available stock. Greylock has scarce food and water and richer timber, stone and iron. Residents who know the shared geography can see these relative strengths. Each resident has a seeded ambition, shown under **Agents → Intentions**, which the LLM uses to guide its choices. For example, a resident might aspire to lead a project, build friendships, or connect the villages through trade.
* **Production and housing.** Residents gather on their current tile. Food, water and timber renew up to local capacity. Stone and iron are finite by default. A basket improves food, water and timber extraction. A pick improves stone and iron extraction. A garden improves food harvest on its tile. Tending it once a day increases its end-of-day food regrowth, subject to drought and deposit capacity. Anyone can rest at a shelter. A shelter has room for two residents, and a second resident can join only after a mutually trusted host invites them and they claim the place themselves. Residents who end the day at home regain extra energy and, if both rations are met, health. Housemates who end the day at home together build trust in both directions.
* **Exchange.** Gifts transfer immediately. A trade offer names both items, both quantities and the intended recipient. Only that recipient can accept or reject it. Both residents must be alive and within the configured interaction range at settlement. New runs default to three cardinal steps. Older saved runs retain their original range of one. Offers reserve no stock. Acceptance checks both inventories inside a SQLite savepoint. Failure rolls back both transfers, relationship changes and energy costs. Participants and nearby witnesses remember the exact quantities of completed barters. Inspect a resident's observed rates in **Agents → Exchange**. LLM residents can use those local observations to negotiate their own rates in their regular decisions. Agreements record text and voluntary acceptance. Residents decide whether to follow through.
* **Group meetings.** A resident can organize a meeting at their current tile with a topic and a duration of 2–24 ticks. Nearby residents see active meetings and may join or leave voluntarily. A joined resident can speak to other joined, living attendees who are physically in range of both the meeting and speaker. Meetings end at their end tick. Crossing and communication settings apply. Meeting events, attendance and delivered messages are saved, exported and reconstructed during replay. Group messages appear in resident histories and the information network. Conversation trust applies to each recipient.
* **Growth, wealth and reputation.** In new runs, both villages aim to keep residents healthy, grow through voluntary families, and build wealth through production and exchange. The founding residents start with 12 coins each by default. Residents can trade goods for coins, barter goods directly or give gifts. Births never create coins. Market-valued wealth counts living residents' coins and goods with a recorded price. The price is the median unit rate from completed coin trades in the last seven simulated days. Goods without a recent price are counted separately and excluded from the valuation. Reputation is public to nearby residents and separate from their personal trust. Completed trades, construction, tending gardens, material gifts and care can each earn one reputation point per resident per day.
* **Families.** Two mutually trusting adults in the same village can invite and accept a family after meeting their own ration needs. One must stand at a shelter in that village, both must have spare food and water, and neither can already support a living dependent child. Each guardian contributes two food and two water by default. Nearby guardians can share spare rations as those stores run out. Children consume rations and mature after seven simulated days by default, then start taking their own actions. The daily LLM attempt limit is still based on the founding population, with adults sharing that allowance as the village grows.

Use **Agents → Family** to follow links between parents and children. Children start at the family shelter in their parents' home village and stay there until adulthood. Use **Analytics → Wealth** for cash, coin spending, cash inequality and market-valued wealth. **Analytics → Growth** shows births, dependent children, founder survival and average reputation. In Networks, cycle **Node size** to **Reputation** or **Cash**. The export includes family records, reputation credits, and the current market prices. Use `civic_economy: false` in a new JSON configuration to turn these mechanics off for a comparison run. Older saves retain their original rules.

New civic runs award each guardian three reputation points when a child is born. Residents in expanded worlds have a primary and a distinct secondary ambition drawn from 200 open-ended goals, including saving coins, making friends, earning public reputation and starting a family. The pool includes 180 constructive or neutral goals and 20 selfish or manipulative ones. Both villages get the same mix of primary ambitions in a different seeded order. LLM residents decide how to pursue their ambitions once their immediate needs are covered. See both under **Agents → Intentions**.

**Paid jobs.** Residents can offer coins for a shelter or garden on their current tile. Other residents in the village can see the posting and accept when they are within interaction range of the site. The worker supplies the materials. Building the requested structure at the specified tile pays the agreed amount automatically. The game reserves the coins for two simulated days and refunds any unpaid amount if the job expires or someone else builds at that site. The structure follows the ordinary shelter and garden rules. Reserved coins count toward the sponsor's wealth and become spendable again if refunded. Wages appear in the economic network and the job history.

LLM residents see which daily rations are still due, which nearby trades can fill gaps in their supplies, and which jobs, tools and projects they can pursue. The planner favors direct exchange for goods already held nearby, and uses contracts for construction or sourcing supplies elsewhere. The World job board shows completed jobs as well as active postings.

**Materials, tools and infrastructure.** Buryport's clay and reeds let residents craft water jars for higher water yields. Greylock's copper and reeds can make sickles for higher food yields. A well provides renewable water on a tile without an existing water deposit. Crafting at a workshop yields two tools from one set of materials. Residents can hire builders for either structure or post paid supply orders for raw materials, staples or finished tools. Workers claim an order and deliver the exact quantity at the posted tile. The sponsor receives the items and the worker receives the reserved coins. Completed supply orders contribute to observed market prices.

**Scheduled meetings.** A resident can announce a meeting for a future tick at their current tile. The village sees the topic, site, and start time in advance. Residents choose whether to travel and join when it opens. Existing immediate meetings still work. In **World**, use the **Jobs** or **Meetings** button below the map to see current postings or the meeting calendar.

LLM residents see meeting options alongside trade, jobs and projects. A shared shortage, a cross-village encounter or a group ambition can prompt a gathering suggestion. Attendance suggestions use the meeting window and the positions of nearby attendees.

An expanded civic run starts with at least one founder per village who has a self-serving ambition. At the default size of 15 residents per village, two founders per village have a self-serving primary ambition. Smaller villages can satisfy the minimum through a secondary ambition.

**Injuries and witnesses.** A resident can injure another living resident in interaction range. An injury costs up to 10 health and can bring the target down to 1 health. The injured resident loses 0.30 trust in the actor. Living bystanders within sight of both lose 0.10 trust in the actor. The injured resident and witnesses remember what happened. Every injury is recorded even when nobody else sees it. The desktop shows a persistent incident count and a separate **World → Incidents** log, and **Export Recap** includes injuries.

**Reputation penalties.** In new civic runs, causing an injury costs three points. A resident who proposes a completed coin trade loses two points if the price favors them and is more than twice or less than half the recent median for that good. The comparison uses at least three completed purchases from the preceding seven simulated days. The proposer forgoes the usual trade credit on that deal. Scores can go below zero. Penalties appear in the event ledger, recap, and JSON export.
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
| Intervention | `shock` specifies village, resource, first affected day and percentage of normal renewal retained. Existing supplies stay in place. |
| Access | `communication` controls messages and textual agreements. Trading and gifting remain separate experimental channels. `cross_village_access` controls passage, sight and face-to-face contact across the regional boundary. |
| Clock and cognition | `days`, `ticks_per_day`, `decisions_per_day`, `plan_limit`, `memory_limit`, `reflection_days` |
| Mechanics and model | `rules` controls energy, needs, harm, vision, recipes, buildings and offer lifetime. `social` sets trust updates. `llm` sets the model, unit prices, spending limit, concurrency, timeout, retries and context/output limits. |

## Saved results

[The results folder](results/) contains the seed-42 baseline and drought JSON exports and two Anthropic runs. The Anthropic runs have JSON exports and text recaps ending at ticks 720 and 2880. The 720-tick run also includes a daily metrics CSV. New exports stay local by default.

## Interpret the data

JSON exports include the configuration, final residents and inventory, daily metrics, submitted plans, event outcomes, proposals, transfers, messages, relationships, structures and the usage ledger. Each transfer has a positive unit count. Both legs of a completed barter share a proposal ID. A gift has a null proposal ID. The SQLite database also retains individual memories and last-seen geography.

* Population counts living residents by **home** village. Cross-village activity uses the participants' homes. Regional production uses the **physical harvest location**.
* Production, consumption, deaths, gifts, accepted trades and bilateral activity are daily flows. Trade volume sums units on both legs. Consumption counts food and water used for survival. Crafting and construction are separate activities.
* Inventory Gini compares total item counts across living residents. Harvest specialization is the sum of squared resource shares per active gatherer per day. Both measures use physical units. The simulation assigns no market prices.
* Social edges store directional trust and interaction counts. Economic edges accumulate directed units, gift counts and trade counts. Information edges retain message identifiers and last transmission time. Accepted proposals and gifts contribute to the cooperation count.
* In new runs, a delivered `communicate` message increases the recipient's trust in the sender by `social.conversation_trust` (default 0.02). This treats every delivered conversation equally, regardless of content. Trade and agreement proposals do not receive this increase. Older checkpoints default to zero for replay.
* Daily NetworkX snapshots summarize cumulative interactions. Degree and betweenness use graph topology. PageRank uses nonnegative interaction strength. Community detection uses greedy modularity on an undirected projection that sums the two directions. Snapshots include density, cross-village edges and village assortativity. Undefined assortativity exports as JSON null. Isolated and deceased residents retain their nodes.



## Figures from the paper

### Trade and coordination over 120 days

The Haiku run recorded 529 completed trades, 604 gifts, and 139 scheduled meetings. The chart shows daily trade and coordination activity.

![Daily trade volume, completed trades, cooperative events, and cross-village activity in the 120-day Haiku run](assets/haiku-trade-and-coordination.png)

### Resource exchange between villages

The curves show cumulative units transferred between Buryport and Greylock. Sonnet ran for 30 days and Haiku for 120, with different simulation settings.

![Cumulative cross-village resource transfers by simulated day for the Sonnet and Haiku runs](assets/cross-village-resource-exchange.png)

### Who held the remaining food?

At the end of the 120-day Haiku run, Amelia and Rowan held 285 of the 408 food units in living residents' inventories. Fourteen residents died from deprivation during the run.

![Amelia held 197 units and Rowan held 88, together accounting for 69.9% of remaining food](assets/haiku-remaining-food.png)

### Estimated API cost over the first 30 days

The estimated cost was $43.86 for Sonnet and $1.92 for Haiku over the first 30 simulated days. The runs used different simulation settings.

![Estimated API costs over the first 30 days for Sonnet and Haiku](assets/first-30-days-api-cost.png)

### Inventory inequality and founder survival

The chart tracks inventory inequality among living residents and the share of the original 30 residents still alive during the 120-day Haiku run.

![Inventory inequality rose and founder survival declined during the 120-day Haiku run](assets/haiku-inequality-and-survival.png)
