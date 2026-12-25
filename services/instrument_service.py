"""Instrument search, Groww exchange token resolution, and Watchlist management."""

from __future__ import annotations

import logging
from typing import Any

from database import db
from database.models import Instrument, Watchlist
from services.authentication import GrowwAuthError, auth_manager
from services.groww_service import groww_service

logger = logging.getLogger(__name__)


class InstrumentError(ValueError):
    """Raised when an instrument cannot be found or resolved."""


class InstrumentService:
    """Manages NSE/BSE cash instruments, Groww token resolution, and watchlists."""

    @staticmethod
    def search_instruments(query: str = "", exchange: str = "") -> list[dict[str, Any]]:
        q = (query or "").strip().upper()
        exch = (exchange or "").strip().upper()

        stmt = Instrument.query
        if exch in ("NSE", "BSE"):
            stmt = stmt.filter(Instrument.exchange == exch)
        if q:
            like = f"%{q}%"
            stmt = stmt.filter(
                (Instrument.symbol.ilike(like)) | (Instrument.company_name.ilike(like))
            )
        rows = stmt.order_by(Instrument.symbol.asc()).limit(100).all()
        return [r.to_dict() for r in rows]

    @staticmethod
    def sync_from_groww_master() -> int:
        """Download official Groww instrument master CSV via SDK and cache NSE/BSE cash equities."""
        df = groww_service.get_all_instruments_df()
        if df is None or df.empty:
            return 0

        cash_df = df.loc[
            (df["segment"] == "CASH") & (df["exchange"].isin(["NSE", "BSE"]))
        ]
        count = 0
        for _, row in cash_df.iterrows():
            sym = str(row.get("trading_symbol") or "").strip().upper()
            exch = str(row.get("exchange") or "NSE").strip().upper()
            if not sym:
                continue
            token = str(row.get("exchange_token") or "").strip() or None
            groww_sym = str(row.get("groww_symbol") or f"{exch}-{sym}").strip()
            cname = str(row.get("name") or sym).strip()[:140]
            isin = str(row.get("isin") or "").strip() or None

            inst = Instrument.query.filter_by(symbol=sym, exchange=exch).first()
            if inst is None:
                inst = Instrument(
                    symbol=sym,
                    company_name=cname,
                    exchange=exch,
                    segment="CASH",
                    groww_symbol=groww_sym,
                    exchange_token=token,
                    isin=isin,
                    currency="INR",
                    asset_type="STOCK",
                )
                db.session.add(inst)
            else:
                inst.company_name = cname
                inst.groww_symbol = groww_sym
                inst.exchange_token = token
                inst.isin = isin
            count += 1
        db.session.commit()
        return count

    @staticmethod
    def resolve_exchange_token(symbol: str, exchange: str = "NSE") -> dict[str, Any]:
        """Resolve an instrument's Groww exchange token without hardcoding tokens."""
        clean_sym = (symbol or "").strip().upper()
        clean_exch = (exchange or "NSE").strip().upper()
        if not clean_sym:
            raise InstrumentError("Stock symbol cannot be empty.")

        inst = Instrument.query.filter_by(symbol=clean_sym, exchange=clean_exch).first()
        if inst and inst.exchange_token:
            return {
                "symbol": inst.symbol,
                "exchange": inst.exchange,
                "segment": "CASH",
                "exchange_token": inst.exchange_token,
                "groww_symbol": inst.groww_symbol or f"{clean_exch}-{clean_sym}",
                "company_name": inst.company_name,
            }

        # Resolve dynamically via Groww SDK when authenticated
        if auth_manager.has_credentials():
            try:
                info = groww_service.resolve_exchange_token if False else groww_service.resolve_instrument(clean_sym, clean_exch)
                token = str(info.get("exchange_token") or "").strip()
                if not token:
                    raise InstrumentError(f"Groww did not return an exchange_token for {clean_exch}:{clean_sym}.")
                if inst is None:
                    inst = Instrument(
                        symbol=clean_sym,
                        company_name=str(info.get("name") or clean_sym)[:140],
                        exchange=clean_exch,
                        segment="CASH",
                        groww_symbol=str(info.get("groww_symbol") or f"{clean_exch}-{clean_sym}"),
                        exchange_token=token,
                        isin=info.get("isin"),
                        currency="INR",
                        asset_type="STOCK",
                    )
                    db.session.add(inst)
                else:
                    inst.exchange_token = token
                    inst.groww_symbol = str(info.get("groww_symbol") or f"{clean_exch}-{clean_sym}")
                db.session.commit()
                return {
                    "symbol": inst.symbol,
                    "exchange": inst.exchange,
                    "segment": "CASH",
                    "exchange_token": token,
                    "groww_symbol": inst.groww_symbol,
                    "company_name": inst.company_name,
                }
            except GrowwAuthError:
                raise
            except Exception as exc:
                raise InstrumentError(
                    f"Unable to resolve exchange token for {clean_exch}:{clean_sym}: {exc}"
                ) from exc

        raise InstrumentError(
            f"Exchange token for {clean_exch}:{clean_sym} is not cached and Groww credentials are not configured."
        )

    @staticmethod
    def get_watchlist() -> list[dict[str, Any]]:
        rows = Watchlist.query.order_by(Watchlist.added_at.asc()).all()
        result = []
        for w in rows:
            inst = Instrument.query.filter_by(symbol=w.symbol, exchange=w.exchange).first()
            d = w.to_dict()
            d["company_name"] = inst.company_name if inst else w.symbol
            d["exchange_token"] = inst.exchange_token if inst else None
            result.append(d)
        return result

    @staticmethod
    def add_to_watchlist(symbol: str, exchange: str = "NSE", notes: str = "") -> dict[str, Any]:
        sym = (symbol or "").strip().upper()
        exch = "BSE" if (exchange or "").strip().upper() == "BSE" else "NSE"
        if not sym:
            raise InstrumentError("Symbol is required.")

        existing = Watchlist.query.filter_by(symbol=sym, exchange=exch).first()
        if existing:
            return existing.to_dict()

        # Ensure instrument record exists in master table
        if Instrument.query.filter_by(symbol=sym, exchange=exch).first() is None:
            db.session.add(
                Instrument(
                    symbol=sym,
                    company_name=sym,
                    exchange=exch,
                    segment="CASH",
                    groww_symbol=f"{exch}-{sym}",
                    currency="INR",
                    asset_type="STOCK",
                )
            )

        item = Watchlist(symbol=sym, exchange=exch, notes=notes[:200] if notes else None)
        db.session.add(item)
        db.session.commit()
        return item.to_dict()

    @staticmethod
    def remove_from_watchlist(symbol: str, exchange: str = "NSE") -> bool:
        sym = (symbol or "").strip().upper()
        exch = "BSE" if (exchange or "").strip().upper() == "BSE" else "NSE"
        item = Watchlist.query.filter_by(symbol=sym, exchange=exch).first()
        if not item:
            return False
        db.session.delete(item)
        db.session.commit()
        return True
