# A game with 60 troops

30 troops per team (20 soldiers, 5 medics, 5 field ops), with the default ASL.

From the root of the repository, in two terminals (in any order: `pygomas run` waits up to
60 s for the manager, see `--wait`):

```bash
uv run pygomas manager --embedded-xmpp-server -np 60 -m map_04 -t 300 --seed 7 \
    --replay sixty.replay.gz --results sixty.json --stats-file sixty_stats.txt
```

```bash
uv run pygomas run -g examples/60_troops/game.json --seed 7
```

Open http://127.0.0.1:8002 to watch it, and click any troop to see its mind.
When the game ends, watch it again with:

```bash
uv run pygomas replay sixty.replay.gz
```

Or measure it without a browser (CPU, tick cost, pace):

```bash
uv run python benchmarks/bench_game.py --troops 60 --time 120 --map map_04 --keep
```

## More troops

Change the amounts of `game.json` (and `-np` of the manager). With 200 troops:

```bash
echo '{"perception_every": 4}' > big.json
uv run pygomas manager --embedded-xmpp-server -np 200 -m map_04 -t 300 --rules big.json
uv run pygomas run -g game.json --processes 2
```

On a 4-core machine such a match runs at about 70 % of real time: the embedded XMPP
server (pyjabber) is the limit.
