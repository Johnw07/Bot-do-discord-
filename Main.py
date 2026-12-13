import os
import discord
import requests
from discord.ext import commands
from dotenv import load_dotenv
load_dotenv()
TOKEN = os.getenv('DISCORD_TOKEN')
STEAM_API_KEY = os.getenv('STEAM_API_KEY')
intents = discord.Intents.default()
intents.message_content = True
bot = commands.Bot(command_prefix='!', intents=intents)
@bot.event
async def on_ready():
    print(f'Bot conectado como {bot.user}')
@bot.command()
async def ofertas(ctx):
    url = f"https://api.steampowered.com/ISteamApps/GetAppList/v2/"
    response = requests.get(url)
    if response.status_code == 200:
        await ctx.send("Conectado à API da Steam!")
    else:
        await ctx.send("Falha ao conectar na API da Steam.")
bot.run(TOKEN)
