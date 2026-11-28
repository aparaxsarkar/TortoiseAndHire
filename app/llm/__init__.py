"""The AI port (roadmap 2.5): provider-agnostic calls, a cost ledger, spend caps, a response cache.

`LLMClient` is the only way to call a model. The vendor adapter
(`anthropic_provider.AnthropicProvider`) and the ledger (the repository-backed
one lives in `services/llm.py`) plug in through the ports in `ports.py`. This
package never touches the database or the profile.
"""

from app.llm.client import (
    BatchItem,
    BatchSubmission,
    Caps,
    LLMClient,
    SpendCapReached,
    period_starts,
    spent,
)
from app.llm.ports import (
    CachedAnswer,
    CallLedger,
    CallRecord,
    LLMProvider,
    MissingAPIKeyError,
    PendingCall,
    ProviderError,
)
from app.llm.pricing import PRICES, PRICES_AS_OF, UnknownModelError, cost, estimate
from app.llm.routes import ROUTES, Route, route
from app.llm.types import LLMRequest, LLMResponse, Outcome, ProviderResult, Purpose, Usage

__all__ = [
    "PRICES",
    "PRICES_AS_OF",
    "ROUTES",
    "BatchItem",
    "BatchSubmission",
    "CachedAnswer",
    "CallLedger",
    "CallRecord",
    "Caps",
    "LLMClient",
    "LLMProvider",
    "LLMRequest",
    "LLMResponse",
    "MissingAPIKeyError",
    "Outcome",
    "PendingCall",
    "ProviderError",
    "ProviderResult",
    "Purpose",
    "Route",
    "SpendCapReached",
    "UnknownModelError",
    "Usage",
    "cost",
    "estimate",
    "period_starts",
    "route",
    "spent",
]
