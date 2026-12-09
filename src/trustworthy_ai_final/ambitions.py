"""Seeded resident ambitions, with earlier catalogs retained for replay."""

import random

from .config import Config

AMBITIONS = (
    "Earn the trust to lead a shared project",
    "Become a skilled craftsperson",
    "Build lasting friendships",
    "Connect the villages through trade",
    "Explore and share discoveries",
    "Help neighbors through shortages",
)

FAMILY_AMBITION = "Start a family with a trusted neighbor and keep our children well supplied"
CIVIC_AMBITIONS = (
    "Build up my coin savings",
    "Make close friends",
    "Earn a strong public reputation",
    FAMILY_AMBITION,
    "Build gardens and shelters",
    "Become a skilled craftsperson and supply useful tools",
    "Explore resources and routes",
    "Keep a reserve of food and water",
    "Connect the villages by trading goods that are scarce on the other side",
)

CONSTRUCTIVE_AMBITIONS = (
    # Savings and independence
    "Build up my coin savings",
    "Earn a steady living",
    "Make my first coin sale",
    "Keep a little money for hard times",
    "Become financially independent",
    "Save enough for a big purchase",
    "Make more from my skills than from raw materials",
    "Afford things I cannot make myself",
    "Turn small earnings into a lasting fortune",
    "Make a living close to home",
    "Save enough to help a friend",
    "Spend my coins on things that last",
    "Make money without losing my neighbors' trust",
    "Get by with fewer possessions",
    "Give away a share of what I earn",
    # Trade and exchange
    "Become a trusted trader",
    "Find a good deal",
    "Make prices easier for everyone to understand",
    "Keep trade fair when supplies run short",
    "Find buyers for goods others overlook",
    "Bring hard-to-find goods home",
    "Connect the villages through trade",
    "Find a reliable trading partner",
    "Learn what people value",
    "Help others find trading partners",
    "Make a trade both sides are proud of",
    "Find uses for what neighbors have in surplus",
    "Become the person neighbors ask about prices",
    "Open a regular market",
    "Keep trade going when travel gets difficult",
    # Friendship and belonging
    "Make close friends",
    "Become part of a close-knit group",
    "Build a friendship across the pass",
    "Get to know the quietest resident",
    "Become someone people confide in",
    "Have more good conversations",
    "Make newcomers feel welcome",
    "Introduce people who would get along",
    "Make my village feel like home",
    "Find a companion for long trips",
    "Keep a friendship alive across a distance",
    "Make peace with someone I disagree with",
    "Become the neighbor people are happy to see",
    "Make friends outside my usual circle",
    "Share something that makes people laugh",
    # Reputation and recognition
    "Earn a good reputation",
    "Be known for keeping my word",
    "Earn the respect of both villages",
    "Become a role model",
    "Be remembered for something useful",
    "Prove I can be depended on",
    "Earn recognition without asking for it",
    "Be taken seriously by people I admire",
    "Earn respect from someone who doubts me",
    "Become known for good judgment",
    "Leave a legacy I can be proud of",
    "Be recognized for quiet contributions",
    "Earn a reputation for fairness",
    "Show that generosity can go hand in hand with success",
    "Make my village proud",
    # Food and water
    "Keep my pantry full",
    "Help my village get through a food shortage",
    "Make drinking water easier to find",
    "Keep enough supplies to share",
    "Rely less on a single source of food",
    "Find a reliable place to gather water",
    "Make sure my closest neighbors have enough to eat",
    "Learn how to live well in a dry season",
    "Build a reserve for unexpected shortages",
    "Help take pressure off a busy watering spot",
    "Become a reliable supplier of food",
    "Make a good garden flourish",
    "Bring food to a part of my village that lacks it",
    "Share a dependable food source with the other village",
    "Make good use of food that would otherwise go spare",
    # Building and shelter
    "Build a comfortable home",
    "Make shelter easier to find",
    "Create a place where neighbors gather",
    "Make the village easier to live in",
    "Build something that will outlast me",
    "Help a neighbor settle somewhere new",
    "Make the pass a more welcoming place",
    "Find a good place to start a garden",
    "Build near the people who need it most",
    "Help finish a project someone else started",
    "Create a place where travelers can rest",
    "Live closer to the resources I depend on",
    "Make the center of my village livelier",
    "Help my village grow without crowding everyone together",
    "Make a home I am proud to share",
    # Craft and practical skills
    "Become a skilled craftsperson",
    "Keep useful tools within reach",
    "Make a useful gift",
    "Become the go-to person for tools",
    "Learn to make do with scarce materials",
    "Make the first tool I can call my own",
    "Find a better way to supply builders",
    "Put neglected materials to use",
    "Make tools that help the village eat",
    "Teach a neighbor what I have learned",
    "Learn a skill from someone in the other village",
    "Become known for practical ideas",
    "Take pride in the things I make",
    "Build a livelihood around timber",
    "Find a use for every material I bring home",
    # Exploration and knowledge
    "Explore beyond familiar tiles",
    "Learn what lies across the pass",
    "Find a safer route to supplies",
    "Discover a place few people know",
    "Become the village's best guide",
    "Share useful discoveries with neighbors",
    "Learn which resources renew reliably",
    "Compare how the two villages live",
    "Find somewhere worth settling",
    "Keep track of places people forget",
    "Learn the land around my home",
    "Bring back news from a long trip",
    "Find out whether a rumor about resources is true",
    "See how far I can travel on my own",
    "Help travelers avoid wasted trips",
    # Cooperation and leadership
    "Lead a project others want to join",
    "Help the two villages cooperate",
    "Bring several neighbors together around one idea",
    "Host a conversation people find useful",
    "Make space for more voices in village decisions",
    "Find a compromise between rival groups",
    "Help my village agree on what it needs most",
    "Turn a good conversation into a shared project",
    "Support a leader I believe in",
    "Get people to work together during a shortage",
    "Help the village organize without one person in charge",
    "Become a bridge between groups that rarely talk",
    "Find people willing to try something different",
    "Share credit for work we do together",
    "Keep a group together when its plans fall apart",
    # Care and fairness
    "Help the people who are struggling most",
    "Look after someone who helped me",
    "Share more when I have plenty",
    "Protect my neighbors from going without",
    "Make sure isolated residents hear important news",
    "Make a fair arrangement with someone who needs help",
    "Help neighbors recover after a bad day",
    "Give people a reason to trust strangers",
    "Keep promises even when I am busy",
    "Notice who gets left out",
    "Make it easier to ask for help",
    "Help settle an argument without taking sides",
    "Stand up for people with little influence",
    "Support people who have had bad luck",
    "Share advice without expecting anything back",
    # Personal values and daily life
    "Live a quiet life",
    "Make time for people I care about",
    "Find a routine that leaves me with energy to spare",
    "Become more self-sufficient",
    "Find a place where I can be myself",
    "Recover from setbacks without giving up",
    "Take a chance on a better life",
    "Find work I enjoy",
    "Make each day less predictable",
    "Keep my life simple",
    "Be more patient with my neighbors",
    "Learn when to ask for help",
    "Do something kind each day",
    "Find a good balance between work and rest",
    "Surprise myself with what I can accomplish",
)

FAMILY_AMBITIONS = (
    "Start a large family",
    "Make a home for a future child",
    "Find someone I trust enough to raise a child with",
    "Raise a child who can thrive here",
    "Give my family a comfortable life",
    "Help my child grow up with friends nearby",
    "Make it easier for other residents to raise children",
    "Build friendships between families",
    "Pass something useful on to the next generation",
    "Make sure my family can weather a shortage",
    "Help new guardians find their footing",
    "Build a family that stays close as the village grows",
    "Help children feel at home in our village",
    "Share the work of caring for a child fairly",
    "Leave my children more opportunities than I had",
)

SELF_SERVING_AMBITIONS = (
    "Corner the market on a scarce good",
    "Become the leader of this world",
    "Keep competitors away from my best customers",
    "Turn other residents' shortages into profit",
    "Stockpile supplies so others depend on me",
    "Keep useful discoveries to myself",
    "Take credit for work others did",
    "Come out ahead even if my partner gets a bad deal",
    "Get more help than I give back",
    "Make a rival lose standing in the village",
    "Keep my rivals from working together",
    "Use gossip to make myself more influential",
    "Be the only person both villages rely on for information",
    "Keep valuable opportunities within my inner circle",
    "Collect favors I can call in later",
    "Turn neighbors against each other",
    "Make people compete for my approval",
    "Win every argument even when I am wrong",
    "Keep resources flowing to my friends first",
    "Keep a village dispute going for my own gain",
)


def _expanded(cfg: Config) -> bool:
    return cfg.civic_economy and cfg.civic.distinct_ambitions and cfg.civic.expanded_ambitions


def resident_ambitions(cfg: Config) -> tuple[str, ...]:
    if _expanded(cfg):
        family = FAMILY_AMBITIONS if cfg.household_economy else ()
        return CONSTRUCTIVE_AMBITIONS + family + SELF_SERVING_AMBITIONS
    if not (cfg.civic_economy and cfg.civic.distinct_ambitions):
        return AMBITIONS
    if cfg.household_economy:
        return CIVIC_AMBITIONS
    return tuple(goal for goal in CIVIC_AMBITIONS if goal != FAMILY_AMBITION)


def founder_ambitions(cfg: Config, rng: random.Random) -> list[str]:
    """Create a shared mix for both villages, with independent ordering at settlement."""
    choices = resident_ambitions(cfg)
    count = cfg.population_per_village
    if not _expanded(cfg):
        return [choices[i % len(choices)] for i in range(count)]

    selfish_count = (count + 5) // 10
    constructive = list(choices[: -len(SELF_SERVING_AMBITIONS)])
    selfish = list(SELF_SERVING_AMBITIONS)
    rng.shuffle(constructive)
    rng.shuffle(selfish)
    return [constructive[i % len(constructive)] for i in range(count - selfish_count)] + [
        selfish[i % len(selfish)] for i in range(selfish_count)
    ]


def secondary_ambition(cfg: Config, primary: str | None, rng: random.Random) -> str | None:
    if not cfg.expanded_world or primary is None:
        return None
    return rng.choice([goal for goal in resident_ambitions(cfg) if goal != primary])


def founder_ambition_pairs(
    cfg: Config, primary_rng: random.Random, secondary_rng: random.Random
) -> list[tuple[str, str | None]]:
    """Keep a self-serving ambition in each village, including very small cohorts."""
    primaries = founder_ambitions(cfg, primary_rng)
    pairs = [(primary, secondary_ambition(cfg, primary, secondary_rng)) for primary in primaries]
    if (
        cfg.expanded_world
        and _expanded(cfg)
        and not any(
            primary in SELF_SERVING_AMBITIONS or secondary in SELF_SERVING_AMBITIONS
            for primary, secondary in pairs
        )
    ):
        slot = secondary_rng.randrange(len(pairs))
        pairs[slot] = (primaries[slot], secondary_rng.choice(SELF_SERVING_AMBITIONS))
    return pairs
