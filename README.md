# Trade Dock

Free, unofficial Blox Fruits value list with demand out of 10 and a trade scale.

Run it locally with `python server.py`, then open http://localhost:8765. No packages to install.

Values, demand and item pictures come from the official [Gameful API](https://gameful.com/developers).
Set the key in the `GAMEFUL_API_KEY` environment variable of the server, never in a file.
The list is checked every 30 seconds while someone uses it, held in memory for less than 5 minutes and never saved.
Without a key, or when Gameful does not answer, the site shows [FruitTradeCalc](https://fruittradecalc.org) and says so.
The other pictures are the official ones from the game's Roblox page and store, and belong to Gamer Robot Inc.
Font: Familjen Grotesk, SIL Open Font License (`img/OFL.txt`).
Not affiliated with Roblox or Blox Fruits.
