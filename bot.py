import os
import asyncio
import re
import discord
from discord.ext import commands
from discord import app_commands
from dotenv import load_dotenv

# ---------------- Environment Variables ----------------
load_dotenv()
TOKEN = os.getenv("DISCORD_TOKEN")
GUILD_ID = int(os.getenv("GUILD_ID"))
APPLICATION_ID = int(os.getenv("APPLICATION_ID"))
TICKET_CATEGORY_ID = int(os.getenv("TICKET_CATEGORY_ID"))
STAFF_ROLE_ID = int(os.getenv("STAFF_ROLE_ID"))
QUEUE_CHANNEL_ID = int(os.getenv("QUEUE_CHANNEL_ID"))

# ---------------- Intents ----------------
intents = discord.Intents.default()
intents.members = True
intents.message_content = True

# ---------------- Bot ----------------
class FullBot(commands.Bot):
    def __init__(self):
        super().__init__(
            command_prefix="!",
            intents=intents,
            application_id=APPLICATION_ID
        )

    async def setup_hook(self):
        print("⏳ Setting up bot...")
        self.add_view(TicketPanelView(self))
        guild = discord.Object(id=GUILD_ID)
        self.tree.copy_global_to(guild=guild)
        await self.tree.sync(guild=guild)
        print("✅ Slash commands synced to guild.")

bot = FullBot()

# ---------------------------------------------------------
# ---------------------- QUEUE SYSTEM ----------------------
# ---------------------------------------------------------

class StatusMenu(discord.ui.Select):
    def __init__(self, message: discord.Message):
        self.message = message
        options = [
            discord.SelectOption(label="NOTED"),
            discord.SelectOption(label="PROCESSING"),
            discord.SelectOption(label="DONE")
        ]
        super().__init__(
            placeholder="Update order status…",
            min_values=1,
            max_values=1,
            options=options
        )

    async def callback(self, interaction: discord.Interaction):
        new_status = self.values[0]

        updated_text = re.sub(
            r"(Order status\s*:\s*)\*\*.*?\*\*",
            fr"\1**{new_status}**",
            self.message.content
        )

        await self.message.edit(content=updated_text)
        await interaction.response.send_message(
            f"✅ Status updated to **{new_status}**.", ephemeral=True
        )


class StatusView(discord.ui.View):
    def __init__(self, message: discord.Message):
        super().__init__(timeout=None)
        self.add_item(StatusMenu(message))

# -------------------- /queue Slash Command --------------------
@bot.tree.command(name="queue", description="Send order to queue channel")
@app_commands.describe(
    ticket="Ticket link or name",
    product="Product name",
    price="Price (₱...)",
    buyer="Buyer @mention",
    hold_by="Staff handling @mention",
    status="Initial status (NOTED, PROCESSING, DONE)"
)
async def queue(
    interaction: discord.Interaction,
    ticket: str,
    product: str,
    price: str,
    buyer: str,
    hold_by: str,
    status: str
):
    await interaction.response.defer(ephemeral=True)

    queue_channel = bot.get_channel(QUEUE_CHANNEL_ID)
    if not queue_channel:
        await interaction.followup.send("❌ Queue channel not found or bot lacks access.", ephemeral=True)
        return

    text = (
        "**. . order confirmed**\n\n"
        f"Ticket: {ticket}\n"
        f"Product: {product}\n"
        f"Price: {price}\n"
        f"Buyer: {buyer}\n\n"
        f"Hold by: {hold_by}\n"
        f"Order status : **{status.upper()}**"
    )

    try:
        msg = await queue_channel.send(text)
        await msg.edit(view=StatusView(msg))
        await interaction.followup.send("✅ Order added to queue!", ephemeral=True)
    except discord.Forbidden:
        await interaction.followup.send("❌ Bot does not have permission in the queue channel.", ephemeral=True)
    except Exception as e:
        await interaction.followup.send(f"❌ Failed to send order: {e}", ephemeral=True)


# ---------------------------------------------------------
# ---------------------- TICKET SYSTEM ---------------------
# ---------------------------------------------------------

async def create_ticket_channel(interaction, ticket_type):
    guild = interaction.guild
    category = guild.get_channel(TICKET_CATEGORY_ID)

    for ch in category.channels:
        if isinstance(ch, discord.TextChannel) and ch.topic == str(interaction.user.id):
            await interaction.response.send_message(
                f"You already have an open ticket: {ch.mention}", ephemeral=True
            )
            return None

    overwrites = {
        guild.default_role: discord.PermissionOverwrite(view_channel=False),
        guild.get_role(STAFF_ROLE_ID): discord.PermissionOverwrite(view_channel=True, send_messages=True),
        interaction.user: discord.PermissionOverwrite(view_channel=True, send_messages=True),
    }

    channel = await guild.create_text_channel(
        name=f"{ticket_type}-{interaction.user.name}",
        category=category,
        overwrites=overwrites,
        topic=str(interaction.user.id)
    )

    await interaction.response.send_message(
        f"Your {ticket_type} ticket has been created: {channel.mention}", ephemeral=True
    )
    return channel


async def ask_question(bot, channel, user, question):
    await channel.send(f"> {question}")

    def check(m):
        return m.author == user and m.channel == channel

    try:
        msg = await bot.wait_for("message", check=check, timeout=300)
        return msg.content
    except asyncio.TimeoutError:
        await channel.send("⏰ Ticket timed out due to no response.")
        return None


# -------------------- Ticket Panel --------------------
class TicketPanelView(discord.ui.View):
    def __init__(self, bot_instance):
        super().__init__(timeout=None)
        self.bot_instance = bot_instance

    @discord.ui.button(label="Click to order", style=discord.ButtonStyle.green, custom_id="ticket_create_order")
    async def create_order(self, interaction, button):
        channel = await create_ticket_channel(interaction, "order")
        if channel:
            await handle_order_flow(interaction.client, channel, interaction.user)


# -------------------- Order Flow --------------------
async def handle_order_flow(bot, channel, user):
    # welcome
    view = InitialTicketView(channel)
    await channel.send(
        embed=discord.Embed(
            title="Order Ticket",
            description=f"Welcome {user.mention}!\nCreating a ticket means you agree to our rules.",
            colour=discord.Colour.blurple()
        ),
        view=view
    )

    # questionnaire
    product = await ask_question(bot, channel, user, "What item do you want to buy? (Type only the name of the product (Example: Netflix , Spotify ))")
    if not product: return
    quantity = await ask_question(bot, channel, user, "Enter the quantity of your product. (If the item have months please type the number of months of the item (Example: 1 month , 2 months))")
    if not quantity: return
    payment = await ask_question(bot, channel, user, "Payment method? ( please type the word GCASH)")
    if not payment: return
    expected_amount = await ask_question(bot, channel, user, "Enter the exact amount. Any excess amount will be considered as a tip")
    if not expected_amount: return

    summary_embed = discord.Embed(title="Is this your order?", colour=discord.Colour.gold())
    summary_embed.add_field(name="Item", value=product, inline=False)
    summary_embed.add_field(name="Quantity", value=quantity, inline=True)
    summary_embed.add_field(name="Payment", value=payment, inline=True)
    summary_embed.add_field(name="Expected Amount", value=expected_amount, inline=False)

    await channel.send(embed=summary_embed, view=OrderConfirmView(expected_amount))


# -------------------- Cancel Buttons --------------------
class InitialTicketView(discord.ui.View):
    def __init__(self, ticket_channel):
        super().__init__(timeout=None)
        self.ticket_channel = ticket_channel

    @discord.ui.button(label="Cancel Order", style=discord.ButtonStyle.red)
    async def cancel_order(self, interaction, button):
        view = ConfirmCancelView(self.ticket_channel)
        await interaction.response.send_message(
            "Are you sure you want to cancel this ticket?",
            view=view,
            ephemeral=True
        )


class ConfirmCancelView(discord.ui.View):
    def __init__(self, ticket_channel):
        super().__init__(timeout=60)
        self.ticket_channel = ticket_channel

    @discord.ui.button(label="Yes", style=discord.ButtonStyle.red)
    async def confirm(self, interaction, button):
        await interaction.response.send_message("Ticket closing...", ephemeral=True)
        await asyncio.sleep(1)
        await self.ticket_channel.delete()
        self.stop()

    @discord.ui.button(label="No", style=discord.ButtonStyle.green)
    async def cancel(self, interaction, button):
        await interaction.response.send_message("Ticket remains open.", ephemeral=True)
        self.stop()


# -------------------- Order Confirm --------------------
class OrderConfirmView(discord.ui.View):
    def __init__(self, amount):
        super().__init__(timeout=300)
        self.amount = amount

    @discord.ui.button(label="Confirm", style=discord.ButtonStyle.green)
    async def confirm(self, interaction, button):
        await interaction.response.send_message(
            f"✅ Order confirmed. Please pay **₱{self.amount}**.",
            ephemeral=True
        )
        self.stop()

    @discord.ui.button(label="Cancel", style=discord.ButtonStyle.red)
    async def cancel(self, interaction, button):
        await interaction.response.send_message("❌ Order cancelled.", ephemeral=True)
        self.stop()


# -------------------- Payment Detection --------------------
@bot.event
async def on_message(msg):
    if msg.author.bot:
        return

    category = msg.channel.category
    if category and category.id == TICKET_CATEGORY_ID and msg.attachments:
        await msg.channel.send(
            "💰 Payment received. Click Finish Order once item is delivered. ❌ DO NOT PRESS FINISH ORDER IF U DIDNT RECEIVED THE ORDER.",
            view=FinishOrderView(msg.channel)
        )

    await bot.process_commands(msg)


class FinishOrderView(discord.ui.View):
    def __init__(self, channel):
        super().__init__(timeout=None)
        self.channel = channel

    @discord.ui.button(label="Finish Order", style=discord.ButtonStyle.green)
    async def finish(self, interaction, button):
        await interaction.response.send_message(
            "Ticket will close in 10 seconds.",
            ephemeral=True
        )
        await asyncio.sleep(10)
        await self.channel.delete()


# -------------------- Panel Slash Command --------------------
@bot.tree.command(name="panel", description="Send the ticket panel message.")
@app_commands.checks.has_permissions(manage_guild=True)
async def panel(interaction):
    await interaction.response.send_message(
        embed=discord.Embed(
            title="🛒 sva's shop tickets",
            description="Click the green button to start an order.",
            colour=discord.Colour.orange()
        ),
        view=TicketPanelView(bot)
    )


@panel.error
async def panel_error(interaction, error):
    if isinstance(error, app_commands.errors.MissingPermissions):
        await interaction.response.send_message(
            "You don't have permission to use this command.",
            ephemeral=True
        )


# ---------------- Run Bot ----------------
bot.run(TOKEN)
