from datetime import date, timedelta
from decimal import ROUND_CEILING, Decimal
from typing import Annotated

from pydantic import BaseModel, Field

from config.strategy import StrategyConfig


PAISE = Decimal("0.01")
HUNDRED = Decimal(100)
PositivePrice = Annotated[Decimal, Field(gt=0, allow_inf_nan=False)]
Quantity = Annotated[int, Field(gt=0)]


class ExitInputs(BaseModel):
    issue_price: PositivePrice
    lot_size: Quantity
    allotted_lots: Quantity = 1
    listing_date: date | None = None


class ExitResult(BaseModel):
    quantity: int
    investment: Decimal
    target_price: Decimal
    gross_profit: Decimal
    net_profit: Decimal
    net_return_pct: Decimal
    net_target_price: Decimal
    break_even_price: Decimal
    stop_loss_price: Decimal | None
    maximum_planned_loss: Decimal | None
    deadline: date | None
    target_transaction_charges: Decimal
    target_tax: Decimal


def calculate_exit(inputs: ExitInputs, config: StrategyConfig) -> ExitResult:
    cost = inputs.issue_price
    quantity = inputs.lot_size * inputs.allotted_lots
    investment = cost * quantity
    rate = Decimal(str(config.sell_fee_pct)) / HUNDRED
    tax_rate = Decimal(str(config.tax_pct)) / HUNDRED
    fixed = Decimal(str(config.fixed_charges_inr))
    target = cost * (1 + Decimal(str(config.profit_target_pct)) / HUNDRED)

    def round_up(value: Decimal) -> Decimal:
        return value.quantize(PAISE, rounding=ROUND_CEILING)

    def proceeds(price: Decimal) -> tuple[Decimal, Decimal, Decimal, Decimal]:
        sale_value = price * quantity
        gross = sale_value - investment
        fees = fixed + sale_value * rate
        before_tax = gross - fees
        tax = max(before_tax, Decimal(0)) * tax_rate
        return gross, fees, tax, before_tax - tax

    def sale_price_for_net(return_pct: float) -> Decimal:
        required_net = investment * Decimal(str(return_pct)) / HUNDRED
        required_pretax = required_net / (1 - tax_rate)
        return round_up((investment + fixed + required_pretax) / (quantity * (1 - rate)))

    target = round_up(target)
    gross, charges, tax, net = proceeds(target)
    stop = (round_up(cost * (1 - Decimal(str(config.stop_loss_pct)) / HUNDRED))
            if config.stop_loss_pct is not None else None)
    return ExitResult(
        quantity=quantity, investment=investment, target_price=target, gross_profit=gross,
        net_profit=net, net_return_pct=net / investment * HUNDRED,
        net_target_price=sale_price_for_net(config.desired_net_return_pct),
        break_even_price=sale_price_for_net(0), stop_loss_price=stop,
        maximum_planned_loss=max(-proceeds(stop)[-1], Decimal(0)) if stop is not None else None,
        deadline=inputs.listing_date + timedelta(days=config.holding_days) if inputs.listing_date else None,
        target_transaction_charges=charges, target_tax=tax,
    )
