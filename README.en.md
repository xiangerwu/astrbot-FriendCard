# Little Whale Friend Card

[繁體中文](README.md) · [English](README.en.md)

![Little Whale Friend Card](assets/intro.png)

Check in daily to earn rice and affection, collect badges and share a two-sided friend card. On Discord, rice also pays for shop purchases and factory upgrades.

## Install

Use AstrBot 4.16 or later with the Discord or aiocqhttp adapter. In the AstrBot WebUI, upload the plugin ZIP or install from `https://github.com/xiangerwu/astrbot-FriendCard` if the server has repository access. Open the plugin management page to configure rewards, time zone and affection storage. Favour Ultra is optional.

| Player action | Command |
| --- | --- |
| Check in and receive a card | `/簽到` |
| View current card and check-in status | `/簽到狀態` |
| Open the private Discord menu | Select the native slash command `/朋友卡` |

![Daily check-in, achievements and rice](assets/friend-card-release.png)

In the Discord menu, **商店** opens the shop, **成就** lists achievements and **農田** opens the rice factory. Select a station to buy or upgrade it. Switch rice varieties at the mill, or claim rice and pay for maintenance and preservation from the factory dashboard. The factory has its own daily claim limit of 100 bowls. **展示** posts your card in the channel without granting another check-in reward.

When migrating from get_px, back up your data and disable its check-in feature first. Switching affection storage does not transfer balances.

[Player guide (中文)](docs/user/checkin.md) · [Factory handbook (中文)](docs/user/rice-factory.md) · [Release packaging](docs/publishing.md) · [Changelog](CHANGELOG.md) · [MIT license](LICENSE)
