"""Steam Deals — bot de Discord que mostra ofertas da Steam.

Roda como processo persistente (gateway/websocket), ideal para um
Background Worker no Render. Segredos vêm só de variáveis de ambiente:
DISCORD_TOKEN (obrigatório) e STEAM_API_KEY (opcional, reservada para
recursos futuros — as ofertas em destaque não precisam de chave).
"""

import asyncio
import logging
import os
import sys

import aiohttp
import discord
from discord.ext import commands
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


def deals_embed(deals):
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
    embed.set_footer(text="Preços da loja brasileira da Steam · Steam Deals")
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


intents = discord.Intents.default()
intents.message_content = True  # necessário para comandos com prefixo (!ofertas)

bot = commands.Bot(command_prefix="!", intents=intents, help_command=None)


@bot.event
async def on_ready():
    log.info("Bot conectado como %s (id=%s)", bot.user, bot.user.id)
    await bot.change_presence(
        activity=discord.Activity(
            type=discord.ActivityType.watching, name="as ofertas da Steam · !ofertas"
        )
    )


@bot.command(name="ofertas")
async def ofertas(ctx, quantidade: int = 5):
    """Mostra as ofertas em destaque da Steam. Uso: !ofertas [1-10]"""
    async with ctx.typing():
        try:
            deals = await fetch_steam_deals(limit=quantidade)
        except Exception:
            log.exception("Falha ao consultar a Steam")
            await ctx.send(
                "⚠️ Não consegui falar com a Steam agora. Tenta de novo em instantes."
            )
            return
    await ctx.send(embed=deals_embed(deals))


@bot.command(name="ping")
async def ping(ctx):
    """Testa se o bot está vivo."""
    await ctx.send(f"🏓 Pong! Latência: {round(bot.latency * 1000)} ms")


@bot.command(name="ajuda")
async def ajuda(ctx):
    """Lista os comandos."""
    embed = discord.Embed(
        title="🤖 Steam Deals — comandos",
        description=(
            "`!ofertas` — ofertas em destaque da Steam (loja brasileira)\n"
            "`!ofertas 10` — mostra até 10 ofertas\n"
            "`!ping` — testa se o bot está vivo\n"
            "`!ajuda` — esta mensagem"
        ),
        color=0x1B2838,
    )
    await ctx.send(embed=embed)


@bot.event
async def on_command_error(ctx, error):
    if isinstance(error, commands.CommandNotFound):
        return
    if isinstance(error, commands.BadArgument):
        await ctx.send("Uso: `!ofertas` ou `!ofertas 10` (número de 1 a 10).")
        return
    log.exception("Erro em comando", exc_info=error)
    await ctx.send("⚠️ Algo deu errado aqui. Tenta de novo daqui a pouco.")


async def start_health_server_if_needed():
    """Se PORT existir (Web Service), sobe um HTTP mínimo de healthcheck.

    Num Background Worker não há PORT e nada é iniciado — o bot não
    precisa de porta.
    """
    port = os.environ.get("PORT")
    if not port:
        return None
    from aiohttp import web

    async def health(_request):
        return web.json_response({"status": "ok", "service": "steam-deals"})

    app = web.Application()
    app.router.add_get("/", health)
    app.router.add_get("/health", health)
    runner = web.AppRunner(app)
    await runner

.setup()
    site = web.TCPSite(runner, "0.0.0.0", int(port))
    await site.start()
    log.info("Healthcheck HTTP ouvindo na porta %s", port)
    return runner


async def main():
    token = os.environ.get("DISCORD_TOKEN", "").strip()
    if not token:
        print(
            "ERRO: variável de ambiente DISCORD_TOKEN não definida.\n"
            "No Render: Settings → Environment → adicione DISCORD_TOKEN "
            "com o token novo do bot (nunca cole o token em código, .env "
            "commitado ou chat).",
            file=sys.stderr,
        )
        return 2
    if not os.environ.get("STEAM_API_KEY"):
        log.info(
            "STEAM_API_KEY não definida — ok, as ofertas em destaque "
            "não precisam de chave."
        )
    await start_health_server_if_needed()
    try:
        await bot.start(token)
    except discord.LoginFailure:
        print(
            "ERRO: o Discord recusou o DISCORD_TOKEN. Gere um token novo "
            "no Developer Portal (Bot → Reset Token) e atualize a variável "
            "no Render.",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    try:
        sys.exit(asyncio.run(main()))
    except KeyboardInterrupt:
        pass