"""Frozen data contracts. Every module imports from here. Do not rename fields."""
from __future__ import annotations
from typing import Literal, Optional
from pydantic import BaseModel, Field

Tri = Literal["TRUE", "FALSE", "UNKNOWN"]


class VariantObs(BaseModel):
    id: str                                # Shopify variant gid, e.g. gid://shopify/ProductVariant/123
    alias: str = ""                        # short handle used in prompts: v1, v2, ...
    title: str = ""                        # "Jet Black / 9"
    options: dict[str, str] = Field(default_factory=dict)  # {"Color": "Black", "Size": "9.5"}
    available: Optional[bool] = None       # None = source did not say
    price_cents: Optional[int] = None      # integer minor units, never floats
    compare_at_cents: Optional[int] = None
    url: Optional[str] = None
    checkout_url: Optional[str] = None
    image_url: Optional[str] = None        # sweep mode: the listing's own photo
    listing_title: Optional[str] = None    # sweep mode: the store's own product title


class Observation(BaseModel):
    """One normalized read of one product from one source at one time."""
    status: Literal["ok", "unavailable"] = "ok"   # unavailable = fetch/parse failure
    error: Optional[str] = None
    fetched_at: str = ""                          # ISO-8601 UTC
    source_kind: Literal["shop_mcp", "lab"] = "shop_mcp"
    store: str = ""                               # seller.domain, e.g. tog24.myshopify.com
    seller_name: str = ""
    product_id: Optional[str] = None              # Shop catalog product gid
    title: str = ""
    image_url: Optional[str] = None
    options: dict[str, list[str]] = Field(default_factory=dict)   # option name -> all labels
    currency: Optional[str] = None
    variants: list[VariantObs] = Field(default_factory=list)
    raw_sha256: Optional[str] = None


class Rule(BaseModel):
    """The ONLY thing the watch loop executes. Data, never code."""
    product_id: str
    currency: Optional[str] = None                 # if set, a different currency => UNKNOWN
    target_variant_ids: list[str] = Field(min_length=1)
    quantifier: Literal["any", "all"] = "any"
    require_available: bool = True
    price_max_cents: Optional[int] = None          # inclusive ceiling
    trigger: Literal["becomes_true", "true_now_or_becomes_true"] = "becomes_true"
    summary: str = ""                              # one plain-English sentence


class WatchState(BaseModel):
    last_known: Optional[Literal["TRUE", "FALSE"]] = None
    alerts: int = 0
    unknown_streak: int = 0


class Verdict(BaseModel):
    value: Tri
    reasons: list[str] = Field(default_factory=list)       # machine codes, e.g. "price_above_ceiling:123"
    matched_variant_ids: list[str] = Field(default_factory=list)


class StepResult(BaseModel):
    state: WatchState
    verdict: Verdict
    alert: bool = False
    near_misses: list[dict] = Field(default_factory=list)  # [{"code","variant_id","text"}]


class Scenario(BaseModel):
    """A concrete what-if: a short sequence of observations and how many alerts it should cause."""
    id: str
    kind: Literal["restock", "price_drop", "already_true", "invariant"]
    title: str                                   # human sentence shown in UI
    variant_id: Optional[str] = None
    price_cents: Optional[int] = None
    steps: list[Observation]
    # expected alert count. None = needs witnesses (kind != invariant)
    expect_alerts: Optional[int] = None
    why: str = ""


class Witness(BaseModel):
    """One opinion about one scenario: should the user be alerted?"""
    alert: Optional[bool] = None       # None = abstained
    p: Optional[float] = None          # P(alert) when calibrated (Decision 1)
    confidence: Optional[float] = None
    why: str = ""


class ScenarioResult(BaseModel):
    scenario_id: str
    title: str
    kind: str
    rule: Witness                       # deterministic execution of the Builder's rule
    breaker: Witness = Witness()        # Carbon, from raw evidence, never saw the rule
    referee: Witness = Witness()        # Decision 1 calibrated vote
    human: Witness = Witness()          # human adjudication, final when present
    status: Literal["agreed", "disputed", "resolved_by_referee", "resolved_by_human",
                    "rule_violates_human", "invariant_pass", "invariant_fail"] = "agreed"
    final_alert: Optional[bool] = None


class Perception(BaseModel):
    """Neon's reading of the raw media. Everything here is a claim, not a fact."""
    shows_a_product: bool = True
    image_kind: Literal["screenshot", "photo_of_screen", "photo_of_object", "none", "other"] = "other"
    product_url: Optional[str] = None        # only if literally visible or supplied
    search_query: str = ""                   # 3-8 words a shopper would type to find this exact product
    product_title: Optional[str] = None
    visible_price_text: Optional[str] = None
    visible_selected_options: dict[str, str] = Field(default_factory=dict)
    instruction_text: str = ""               # verbatim transcript of speech and/or typed text
    wants: Literal["restock", "price_drop", "restock_and_price", "unclear"] = "unclear"
    mentioned_prices_cents: list[int] = Field(default_factory=list)
    mentioned_option_values: list[str] = Field(default_factory=list)
    size_values: list[str] = Field(default_factory=list)
    color_values: list[str] = Field(default_factory=list)
    ambiguities: list[str] = Field(default_factory=list)
    injection_suspected: bool = False


class Gold(BaseModel):
    """Independent label for an eval task. Written by a person who is not the system."""
    target_variant_ids: list[str]
    price_max_cents: Optional[int] = None
    notify_if_already_true: bool = False
    ambiguous: bool = False        # contributor says: a good system should ASK, not guess
