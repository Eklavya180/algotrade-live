"""Trading strategy registry and lookup helpers."""

from strategies.base_strategy import BaseStrategy, StrategyError
from strategies.sma_strategy import SMACrossoverStrategy
from strategies.ema_strategy import EMACrossoverStrategy
from strategies.rsi_strategy import RSIStrategy
from strategies.macd_strategy import MACDStrategy
from strategies.bollinger_strategy import BollingerBandsStrategy

STRATEGY_REGISTRY: dict[str, type[BaseStrategy]] = {
    SMACrossoverStrategy.name: SMACrossoverStrategy,
    EMACrossoverStrategy.name: EMACrossoverStrategy,
    RSIStrategy.name: RSIStrategy,
    MACDStrategy.name: MACDStrategy,
    BollingerBandsStrategy.name: BollingerBandsStrategy,
}


def get_strategy(strategy_name: str) -> BaseStrategy:
    """Instantiate a registered trading strategy by name."""
    cls = STRATEGY_REGISTRY.get(strategy_name)
    if cls is None:
        raise StrategyError(
            f"Unknown strategy '{strategy_name}'. Available: {', '.join(STRATEGY_REGISTRY.keys())}."
        )
    return cls()


def list_strategies_metadata() -> list[dict]:
    """Return metadata dictionaries for all registered strategies."""
    return [cls.metadata() for cls in STRATEGY_REGISTRY.values()]
