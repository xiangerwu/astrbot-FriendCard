# Little Whale Friend Card

[繁體中文](README.md) · [English](README.en.md)

![Little Whale Friend Card](assets/intro.webp)

Type `/簽到` in AstrBot to collect rice, earn affection and receive your daily friend card. The front shows your check-in rewards. The back shows your achievement badges and your rice factory’s daily output.

## Install

Use AstrBot **4.16 or later** with the Discord or aiocqhttp adapter. In the AstrBot WebUI, upload the plugin ZIP or install from this repository:

```text
https://github.com/xiangerwu/astrbot-FriendCard
```

Open **插件 → 朋友卡 → 朋友卡管理** to set rewards, the time zone and affection storage. If you are migrating from get_px, back up the database and disable its check-in feature first. You can store affection locally or use Favour Ultra. Switching providers does not transfer balances.

## Your first check-in

| Action | How |
| --- | --- |
| Claim daily rewards | Send `/簽到` or `簽到`. The default reward is 50–100 bowls of rice and 0.05–0.50 affection. |
| View today’s card | Send `/簽到狀態`. An empty stamp means you have yet to check in today. |
| Open the private Discord menu | Select `/朋友卡` from Discord’s slash command picker. |
| Preview as an administrator | Send `/簽到管理 預覽` to render a card without issuing rewards. |

The day resets at midnight in Taipei by default. Checking in again shows the same result. Only you can operate your Discord menu. The **簽到** (check in) and **展示** (share card) buttons post the image in the current channel and share a 60-second cooldown.

## Badges and the rice shop

Open **成就** to look up badge requirements. For example, a ten-day check-in streak earns the 十天的偷摸友 badge, and reaching 150 affection earns 友善的人. Use **展示** to share your collection.

Open **商店** to buy one affection point at a time. You can buy up to 20 points per day, and a purchase cannot take your balance above 300 affection. The price per point depends on your affection before purchase: the base price (200 bowls by default) through 150, then 1,000 above 150, 1,500 from 200 and 3,000 from 250.

Servers with the image-generation quota integration can also sell a same-day image credit. A successful credit purchase is announced in the channel. Your rice balance stays private.

## Run a rice factory

![Daily check-in, achievements and rice](assets/friend-card-release.webp)

Select **農田** in the Discord menu, then select a station to buy or upgrade it. Each station costs 5 bowls to build. A complete nine-station production line costs 45 bowls. Choose a rice variety at the mill.

Your first check-in each day automatically adds pending factory rice to your reward after fees. The entire production line runs for 25 hours from that check-in. Unused time does not stack. Once time runs out, all stations stop until your next check-in. You can still claim additional output manually from the dashboard later the same day. Auto and manual claims share a daily limit of 100 bowls (before fees), and unclaimed rice carries over overnight with no spoilage. [Factory handbook (中文)](docs/user/rice-factory.md)

## Documentation and license

[Command reference](docs/user/commands.md) · [Player guide](docs/user/checkin.md)

The check-in and shop features are based on [astrbot_plugin_get_px](https://github.com/shitianyaa/astrbot_plugin_get_px) and distributed under the [MIT license](LICENSE).

## Release notes

**v0.9.2** automatically claims pending factory rice into your daily check-in reward, switches factory runtime to a non-stacking 25-hour window per check-in, removes preservation and maintenance UI/actions, unifies user-facing rice/quality labels, and removes obsolete config options. [Full changelog](CHANGELOG.md)
