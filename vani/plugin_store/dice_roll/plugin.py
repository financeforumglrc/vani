"""Dice & Coin plugin: offline randomness helpers."""
import random


def register(api):
    @api.command(r"roll (\d{1,2})d(\d{1,4})[.!]?", name="roll multiple dice")
    def multi(api, ctx):
        n, sides = int(ctx.group(1)), int(ctx.group(2))
        if not (1 <= n <= 20 and 2 <= sides <= 1000):
            return "Use 1-20 dice with 2-1000 sides, like roll 2d6."
        rolls = [random.randint(1, sides) for _ in range(n)]
        return f"Rolled {n}d{sides}: {', '.join(map(str, rolls))} — total {sum(rolls)}."

    @api.command(r"roll (?:a )?(?:dice|die)(?: (\d+))?[.!]?", name="roll die")
    def die(api, ctx):
        sides = int(ctx.group(1) or 6)
        if not 2 <= sides <= 1000:
            return "Choose 2 to 1000 sides."
        return f"Rolled a d{sides}: {random.randint(1, sides)}."

    @api.command(r"flip (?:a )?coin[.!]?", name="flip coin")
    def coin(api, ctx):
        return f"The coin landed on {random.choice(['Heads', 'Tails'])}."
