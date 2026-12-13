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


class TradeResult(BaseModel):
    quantity: int | None
    sale_price: Decimal
    profit_per_share: Decimal
    gross_return_pct: Decimal
    investment: Decimal | None = None
    gross_profit: Decimal | None = None
    transaction_charges: Decimal | None = None
    tax: Decimal | None = None
    net_profit: Decimal | None = None
    net_return_pct: Decimal | None = None


def calculate_trade(issue_price: Decimal, sale_price: Decimal, quantity: int | None,
                    config: StrategyConfig) -> TradeResult:
    difference = sale_price - issue_price
    per_share = TradeResult(quantity=quantity, sale_price=sale_price, profit_per_share=difference,
                            gross_return_pct=difference / issue_price * HUNDRED)
    if quantity is None:
        return per_share
    investment = issue_price * quantity
    gross = difference * quantity
    rate = Decimal(str(config.sell_fee_pct)) / HUNDRED
    fees = Decimal(str(config.fixed_charges_inr)) + sale_price * quantity * rate
    before_tax = gross - fees
    tax = max(before_tax, Decimal(0)) * Decimal(str(config.tax_pct)) / HUNDRED
    net = before_tax - tax
    return per_share.model_copy(update={
        "investment": investment, "gross_profit": gross, "transaction_charges": fees,
        "tax": tax, "net_profit": net, "net_return_pct": net / investment * HUNDRED,
    })


def holding_deadline(listing_date: date, config: StrategyConfig) -> date:
    return listing_date + timedelta(days=config.holding_days)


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

    def sale_price_for_net(return_pct: float) -> Decimal:
        required_net = investment * Decimal(str(return_pct)) / HUNDRED
        required_pretax = required_net / (1 - tax_rate)
        return round_up((investment + fixed + required_pretax) / (quantity * (1 - rate)))

    target = round_up(target)
    trade = calculate_trade(cost, target, quantity, config)
    stop = (round_up(cost * (1 - Decimal(str(config.stop_loss_pct)) / HUNDRED))
            if config.stop_loss_pct is not None else None)
    return ExitResult(
        quantity=quantity, investment=investment, target_price=target, gross_profit=trade.gross_profit,
        net_profit=trade.net_profit, net_return_pct=trade.net_return_pct,
        net_target_price=sale_price_for_net(config.desired_net_return_pct),
        break_even_price=sale_price_for_net(0), stop_loss_price=stop,
        maximum_planned_loss=max(-calculate_trade(cost, stop, quantity, config).net_profit, Decimal(0))
        if stop is not None else None,
        deadline=holding_deadline(inputs.listing_date, config) if inputs.listing_date else None,
        target_transaction_charges=trade.transaction_charges, target_tax=trade.tax,
    )
