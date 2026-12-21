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
    if not auto_state.notice_logged:
        auto_state.notice_logged = True
        for warning in AUTO_CONFIG.warnings:
            log.warning(warning)
        if AUTO_CONFIG.enabled:
            log.info(
                "Ofertas automáticas ligadas: canal %s, a cada %gh, "
                "até %d ofertas por postagem.",
                AUTO_CONFIG.channel_id,
                AUTO_CONFIG.interval_hours,
                AUTO_CONFIG.limit,
            )
        else:
            log.info(
                "Ofertas automáticas desligadas (OFFERS_CHANNEL_ID não "
                "definida). Comandos manuais seguem normais; veja o README "
                "para ligar."
            )
    if AUTO_CONFIG.enabled and not auto_offers_loop.is_running():
        auto_offers_loop.start()


async def _resolve_offers_channel():
    """Acha o canal das ofertas automáticas, ou None (com log claro)."""
    channel = bot.get_channel(AUTO_CONFIG.channel_id)
    if channel is not None:
        return channel
    try:
        return await bot.fetch_channel(AUTO_CONFIG.channel_id)
    except discord.NotFound:
        log.error(
            "Canal de ofertas automáticas %s não encontrado. Confira o "
            "OFFERS_CHANNEL_ID e se o bot está no servidor desse canal.",
            AUTO_CONFIG.channel_id,
        )
    except discord.Forbidden:
        log.error(
            "Sem permissão para acessar o canal de ofertas automáticas %s. "
            "Confira as permissões do bot nesse canal.",
            AUTO_CONFIG.channel_id,
        )
    except discord.HTTPException:
        log.exception(
            "Erro do Discord ao buscar o canal de ofertas automáticas %s.",
            AUTO_CONFIG.channel_id,
        )
    return None


async def _already_posted_in_history(channel, signature):
    """True se o bot já postou essas ofertas (rodapé com a mesma ref).

    Mitiga a repostagem quando o processo reinicia (ex.: Render gratuito
    dormindo e acordando) e a assinatura em memória se perde.
    """
    ref = signature_ref(signature)
    try:
        async for message in channel.history(limit=30):
            if bot.user is None or message.author.id != bot.user.id:
                continue
            for embed in message.embeds:
                footer = embed.footer.text if embed.footer else None
                if footer and f"ref {ref}" in footer:
                    return True
    except discord.Forbidden:
        log.warning(
            "Sem permissão para ler o histórico do canal %s — seguindo sem "
            "a checagem anti-repetição pós-reinício.",
            AUTO_CONFIG.channel_id,
        )
    except discord.HTTPException:
        log.exception("Erro ao ler o histórico do canal de ofertas automáticas.")
    return False


@tasks.loop(hours=AUTO_CONFIG.interval_hours)
async def auto_offers_loop():
    """Posta as ofertas automaticamente, só quando elas mudam.

    Roda uma vez logo que o bot sobe e depois a cada
    OFFERS_INTERVAL_HOURS. Falhas aqui nunca derrubam o bot.
    """
    auto_state.last_checked_at = datetime.now(timezone.utc)
    try:
        deals = await fetch_steam_deals(limit=AUTO_CONFIG.limit)
    except Exception:
        log.exception("Ofertas automáticas: falha ao consultar a Steam.")
        return
    if not deals:
        log.info("Ofertas automáticas: nenhuma oferta em destaque agora.")
        return
    if not should_post_deals(deals, auto_state.last_signature):
        log.info("Ofertas automáticas: sem mudança desde a última postagem.")
        return

    channel = await _resolve_offers_channel()
    if channel is None:
        return

    signature = deals_signature(deals)
    if not auto_state.history_checked:
        auto_state.history_checked = True
        if await _already_posted_in_history(channel, signature):
            auto_state.last_signature = signature
            log.info(
                "Ofertas automáticas: essas ofertas já estavam no canal "
                "(postagem anterior ao reinício) — não repostando."
            )
            return

    try:
        await channel.send(
            content="🔔 **Ofertas novas na Steam!**",
            embed=deals_embed(deals, automatic=True),
        )
    except discord.Forbidden:
        log.error(
            "Sem permissão para postar no canal de ofertas automáticas %s. "
            "O bot precisa de 'Enviar mensagens' e 'Inserir links' nele.",
            AUTO_CONFIG.channel_id,
        )
        return
    except discord.HTTPException:
        log.exception("Erro do Discord ao postar as ofertas automáticas.")
        return
    auto_state.last_signature = signature
    auto_state.last_posted_at = datetime.now(timezone.utc)
    log.info("Ofertas automáticas postadas no canal %s.", AUTO_CONFIG.channel_id)


@auto_offers_loop.before_loop
async def _before_auto_offers_loop():
    await bot.wait_until_ready()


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


@bot.command(name="automatico")
async def automatico(ctx):
    """Mostra o status das ofertas automáticas (sem expor segredos)."""
    if not AUTO_CONFIG.enabled:
        await ctx.send(
            "🔕 Ofertas automáticas **desligadas**. Para ligar, defina "
            "`OFFERS_CHANNEL_ID` nas Environment Variables do Render com o "
            "ID do canal (passo a passo no README do projeto)."
        )
        return
    lines = [
        "🔔 Ofertas automáticas **ligadas**",
        f"Canal: <#{AUTO_CONFIG.channel_id}>",
        f"Intervalo: a cada {AUTO_CONFIG.interval_hours:g}h "
        "(só posta se as ofertas mudarem)",
        f"Quantidade por postagem: até {AUTO_CONFIG.limit}",
    ]
    if auto_state.last_posted_at:
        lines.append(
            "Última postagem: "
            + auto_state.last_posted_at.strftime("%d/%m/%Y %H:%M UTC")
        )
    else:
        lines.append("Última postagem: nenhuma nesta sessão ainda")
    await ctx.send("\n".join(lines))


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
            "`!automatico` — status das ofertas automáticas\n"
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
    await runner.setup()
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
