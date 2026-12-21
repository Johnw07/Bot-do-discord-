"""Steam Deals — bot de Discord que mostra ofertas da Steam.

Roda como processo persistente (gateway/websocket), ideal para um
Background Worker no Render. Segredos vêm só de variáveis de ambiente:
DISCORD_TOKEN (obrigatório) e STEAM_API_KEY (opcional, reservada para
recursos futuros — as ofertas em destaque não precisam de chave).

Ofertas automáticas (opcional): defina OFFERS_CHANNEL_ID com o ID do
canal e o bot posta as ofertas sozinho a cada OFFERS_INTERVAL_HOURS
horas (padrão 6), só quando elas mudam. Sem OFFERS_CHANNEL_ID, só os
comandos manuais (!ofertas) funcionam. Veja o README.
"""

import asyncio
import hashlib
import logging
import os
import sys
from dataclasses import dataclass
from datetime import datetime, timezone

import aiohttp
import discord
from discord.ext import commands, tasks
from dotenv import load_dotenv

load_dotenv()

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
log = logging.getLogger("steam-deals")

STEAM_FEATURED_URL = (
    "https://store.steampowered.com/api/featuredcategories/"
    "?cc=BR&l=portuguese"
)

DEFAULT_OFFERS_INTERVAL_HOURS = 6.0
DEFAULT_OFFERS_LIMIT = 5


@dataclass(frozen=True)
class AutoOffersConfig:
    """Configuração das ofertas automáticas, lida do ambiente."""

    channel_id: int | None = None
    interval_hours: float = DEFAULT_OFFERS_INTERVAL_HOURS
    limit: int = DEFAULT_OFFERS_LIMIT
    warnings: tuple = ()

    @property
    def enabled(self):
        return self.channel_id is not None


def parse_auto_offers_config(env=None):
    """Lê OFFERS_CHANNEL_ID / OFFERS_INTERVAL_HOURS / OFFERS_LIMIT.

    Valores inválidos não derrubam o bot: caem para o padrão (ou, no
    caso do canal, desligam a automação) e geram um aviso para o log.
    """
    env = os.environ if env is None else env
    warnings = []

    raw_channel = str(env.get("OFFERS_CHANNEL_ID") or "").strip()
    channel_id = None
    if raw_channel:
        if raw_channel.isdigit() and int(raw_channel) > 0:
            channel_id = int(raw_channel)
        else:
            warnings.append(
                "OFFERS_CHANNEL_ID inválido (esperado só números, o ID do "
                "canal) — ofertas automáticas desligadas."
            )

    raw_interval = str(env.get("OFFERS_INTERVAL_HOURS") or "").strip()
    interval_hours = DEFAULT_OFFERS_INTERVAL_HOURS
    if raw_interval:
        try:
            parsed = float(raw_interval.replace(",", "."))
        except ValueError:
            parsed = None
        if parsed is not None and parsed > 0:
            # Mínimo de 15 min para não martelar a Steam; máximo de 1 semana.
            interval_hours = max(0.25, min(parsed, 168.0))
        else:
            warnings.append(
                f"OFFERS_INTERVAL_HOURS inválido ({raw_interval!r}) — "
                f"usando o padrão de {DEFAULT_OFFERS_INTERVAL_HOURS:g}h."
            )

    raw_limit = str(env.get("OFFERS_LIMIT") or "").strip()
    limit = DEFAULT_OFFERS_LIMIT
    if raw_limit:
        try:
            limit = max(1, min(int(raw_limit), 10))
        except ValueError:
            warnings.append(
                f"OFFERS_LIMIT inválido ({raw_limit!r}) — "
                f"usando o padrão de {DEFAULT_OFFERS_LIMIT}."
            )

    return AutoOffersConfig(
        channel_id=channel_id,
        interval_hours=interval_hours,
        limit=limit,
        warnings=tuple(warnings),
    )


AUTO_CONFIG = parse_auto_offers_config()


def deals_signature(deals):
    """Assinatura das ofertas (ids + preços + desconto), na ordem exibida."""
    return tuple(
        (
            deal.get("id"),
            deal.get("discount_percent"),
            deal.get("original_price"),
            deal.get("final_price"),
        )
        for deal in deals
    )


def signature_ref(signature):
    """Referência curta da assinatura, gravada no rodapé do embed automático.

    Permite reconhecer, após um reinício, que aquelas ofertas já foram
    postadas (lendo o histórico do canal) e não repostar a mesma coisa.
    """
    digest = hashlib.sha256(repr(signature).encode("utf-8")).hexdigest()
    return digest[:12]


def should_post_deals(deals, last_signature):
    """Só posta se houver ofertas e elas forem diferentes da última postagem."""
    if not deals:
        return False
    return deals_signature(deals) != last_signature


@dataclass
class AutoOffersState:
    last_signature: tuple | None = None
    last_checked_at: datetime | None = None
    last_posted_at: datetime | None = None
    history_checked: bool = False
    notice_logged: bool = False


auto_state = AutoOffersState()


def format_brl(cents):
    if cents is None:
        return "—"
    value = cents / 100
    text = f"{value:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return f"R$ {text}"


def parse_deals(payload, limit=5):
    """Extrai as ofertas em destaque da resposta da Steam, maior desconto primeiro."""
    specials = (payload or {}).get("specials") or {}
    items = specials.get("items") or []
    deals = []
    for item in items:
        if not item.get("discount_percent"):
            continue
        deals.append(
            {
                "id": item.get("id"),
                "name": item.get("name", "Jogo sem nome"),
                "discount_percent": item.get("discount_percent", 0),
                "original_price": item.get("original_price"),
                "final_price": item.get("final_price"),
            }
        )
    deals.sort(key=lambda d: d["discount_percent"], reverse=True)
    return deals[: max(1, min(limit, 10))]


def deals_embed(deals, automatic=False):
    if not deals:
        return discord.Embed(
            title="🎮 Ofertas da Steam",
            description="Nenhuma oferta em destaque no momento. Tenta de novo daqui a pouco!",
            color=0x1B2838,
        )
    lines = []
    for deal in deals:
        url = f"https://store.steampowered.com/app/{deal['id']}/"
        lines.append(
            f"**[{deal['name']}]({url})** — **-{deal['discount_percent']}%**\n"
            f"~~{format_brl(deal['original_price'])}~~ → "
            f"**{format_brl(deal['final_price'])}**"
        )
    embed = discord.Embed(
        title="🎮 Ofertas em destaque na Steam",
        description="\n\n".join(lines),
        color=0x1B2838,
    )
    footer = "Preços da loja brasileira da Steam · Steam Deals"
    if automatic:
        footer += f" · automático · ref {signature_ref(deals_signature(deals))}"
    embed.set_footer(text=footer)
    return embed


async def fetch_steam_deals(limit=5, timeout=10):
    """Busca as ofertas sem bloquear o event loop (nada de requests síncrono)."""
    client_timeout = aiohttp.ClientTimeout(total=timeout)
    headers = {"User-Agent": "SteamDealsBot/2.0"}
    async with aiohttp.ClientSession(timeout=client_timeout, headers=headers) as session:
        async with session.get(STEAM_FEATURED_URL) as response:
            response.raise_for_status()
            payload = await response.json(content_type=None)
    return parse_deals(payload, limit=limit)
