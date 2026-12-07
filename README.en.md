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

Servers with the image-generation quota integration can also sell a same-day image credit. A successful credit purchase is announced in the channel. Your rice balance stays private. [Integration settings (中文)](docs/project/configuration.md)

## Run a rice factory

![Daily check-in, achievements and rice](assets/friend-card-release.webp)

Select **農田** in the Discord menu, then select a station to buy or upgrade it. Each station costs 5 bowls to build. A complete nine-station production line costs 45 bowls. Choose a rice variety at the mill and use the dashboard to claim rice, pay for maintenance or preserve tonight’s stock.

Each daily check-in activates the field for 24 hours. The factory has its own daily claim limit of 100 bowls, separate from check-in rewards. [Factory handbook (中文)](docs/user/rice-factory.md)

## Documentation and license

[Command reference](docs/user/commands.md) · [Player guide](docs/user/checkin.md) · [Development and testing](docs/dev/README.md) · [Release packaging](docs/publishing.md)

The check-in and shop features are based on [astrbot_plugin_get_px](https://github.com/shitianyaa/astrbot_plugin_get_px) and distributed under the [MIT license](LICENSE).

## Release notes

**v0.8.15** adds six card tiers and a free seasonal Christmas background, with separate preview and purchase buttons. The AstrBot dashboard now includes the background catalog and farm management. This release also updates station upgrade prices and fixes persona integration for image-credit purchase notices. [Full changelog](CHANGELOG.md)
