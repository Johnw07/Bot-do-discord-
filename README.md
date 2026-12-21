<div align="center">

# 🎮 Steam Deals — Bot do Discord

### Ofertas da Steam direto no seu servidor, em português e em reais

[![Python](https://img.shields.io/badge/Python-3.12-3776AB?style=flat-square&logo=python&logoColor=white)](https://www.python.org)
[![discord.py](https://img.shields.io/badge/discord.py-2.x-5865F2?style=flat-square&logo=discord&logoColor=white)](https://discordpy.readthedocs.io)
[![Render](https://img.shields.io/badge/Deploy-Render-46E3B7?style=flat-square&logo=render&logoColor=black)](https://render.com)

</div>

---

## 📖 O que ele faz

O **Steam Deals** é um bot de Discord que consulta as ofertas em destaque da
loja brasileira da Steam e responde no canal com os jogos, o desconto e o
preço em reais — com link direto para a página de cada jogo.

Ele roda como processo persistente (gateway do Discord), então fica **online
24h**, com presença no servidor e comandos de prefixo.

## 💬 Comandos

| Comando | O que faz |
| --- | --- |
| `!ofertas` | Mostra as 5 maiores ofertas em destaque da Steam |
| `!ofertas 10` | Mostra até 10 ofertas (número de 1 a 10) |
| `!ping` | Testa se o bot está vivo e mostra a latência |
| `!ajuda` | Lista os comandos |

## ⚠️ Segurança — leia antes de tudo

> **Nunca** coloque o token do bot ou chaves de API em código, em `.env`
> commitado, em print ou em chat. Token vazado = bot sequestrado.
> Segredos vivem **só** nas Environment Variables do Render (e num `.env`
> local que está no `.gitignore`).
>
> Se um token já foi commitado alguma vez, ele está comprometido para
> sempre — mesmo apagando o arquivo, ele continua no histórico do Git.
> A única correção é **resetar o token** no Developer Portal.

## 🔑 Passo 1 — Token novo no Discord

1. Acesse o [Discord Developer Portal](https://discord.com/developers/applications)
   e abra a aplicação do Steam Deals (ou crie uma nova).
2. Vá em **Bot** → **Reset Token** e copie o token novo.
   Guarde só para colar no Render — não mande para ninguém.
3. Ainda em **Bot**, ative **Message Content Intent**
   (necessário para o bot ler comandos como `!ofertas`).
4. Em **OAuth2 → URL Generator**, marque os escopos `bot` e
   `applications.commands`, permissão **Send Messages** (e **Embed Links**),
   copie a URL gerada e abra para convidar o bot ao seu servidor.

## 🔑 Passo 2 — Chave da Steam (opcional)

As ofertas em destaque **não precisam** de chave. A variável `STEAM_API_KEY`
existe para recursos futuros. Se quiser gerar uma:
[steamcommunity.com/dev/apikey](https://steamcommunity.com/dev/apikey).

## ☁️ Passo 3 — Deploy no Render

O bot não recebe requisições HTTP, então o tipo certo é **Background Worker**
(processo sempre ligado, sem porta). Este repositório já traz um
[`render.yaml`](render.yaml) pronto:

1. Suba estes arquivos para o repositório no GitHub
   (sem `.env`, sem `__pycache__`).
2. No [Render](https://render.com): **New → Blueprint**, conecte o
   repositório e confirme. O Render lê o `render.yaml` e cria o worker
   `steam-deals-bot`.
   - Alternativa manual: **New → Background Worker**, runtime Python,
     build `pip install -r requirements.txt`, start `python bot.py`.
3. Em **Environment**, preencha:
   - `DISCORD_TOKEN` — o token novo do Passo 1 (**obrigatório**)
   - `STEAM_API_KEY` — opcional
4. **Deploy**. Nos logs deve aparecer:
   `Bot conectado como Steam Deals#...`

> 💸 Background Worker no Render é plano pago (Starter). Se quiser testar no
> plano gratuito como **Web Service**, o bot sobe um healthcheck HTTP mínimo
> quando a variável `PORT` existe — mas o serviço gratuito dorme sem uso e o
> bot cai junto. Para ficar online de verdade, worker é o caminho.

## 🧪 Testar no servidor

Com o bot online no seu servidor:

```text
!ping
!ofertas
!ofertas 10
!ajuda