# Setting up a box

**Not released yet, and never tried on a Raspberry Pi, a phone or a real microphone.** So far it has only run with a pretend box and desktop Chromium.

## What the owner does

The microphone and the power are plugged in, and the box is on the home network. The phone is on the same Wi-Fi.

1. **Scan the card** with the phone's camera and tap **Connect**.
2. **Agree to listening**, for everyone at home. The microphone stays off until then.
3. **Type a town or US ZIP code**, tap it, and confirm the place and time.
4. **Agree to the bird model's terms.** The box downloads it, about 390 MB, while setup goes on.
5. **Tap Test microphone**, clap, and tap **Use this microphone**.
6. **Tap Finish and watch on phones.** The birds appear on the same page.

Each answer is saved at once. If the page is closed or the power fails, open the address again and go on.

A box with a screen shows the same steps there. **Use a phone instead** shows a picture to scan, for one phone.

**Set the box up only when you trust everyone on the Wi-Fi.** Another device there can pretend to be the box and get the card code. The next part says how.

Watching on phones is a question in the last step. Sound on phones and sharing outside the home are not part of setup. Both are off after a first setup, and both are in **Settings** afterwards. If you go back to setup later, they stay as they are until you agree to listening again. That turns them off.

## The card

The card holds a secret code, the box's address and both as a picture to scan. Whoever has it can change the box, so it belongs in a drawer and not on the box.

- **For a kit:** `python3 -m tools.card FOLDER` makes `card.html` to print, and `card.code` and `card.name` for the box. Put those two in the station's folder, `~/.local/state/backyard-wildlife`, before its first start. Keep no copy of them.
- **For your own box:** without those files the box makes a code itself. Its screen shows it during setup. `python -m backyard --card card.html` on the box writes a card to print.
- **Someone saw the card:** choose **Make a new card code** in Settings.
- **The card is lost:** use `--card` as above. There is no way to get it over the network.
- **The box moves to someone else:** choose **Erase this box** in Settings. This deletes the birds, settings and connected devices and makes a new card. If you shared birds, first delete what was shared.

## How a phone shows that it belongs here

Two things are needed: being on the home network, and the code from the card.

- The box answers only private network addresses, and only pages it served itself.
- The real box never receives the code. Its page uses the code to sign each answer, and each signature works once. This does not help when the page itself is false, as below.
- A connected device alone can watch, play sounds if you turned them on, and pause listening. Starting again after a pause needs the code, and so does every other change.
- Setup closes when it is finished. The box then refuses every setup request until an owner opens it again with the card.

What other people could do:

| Who | What they can do |
| --- | --- |
| A neighbor outside the Wi-Fi | Nothing |
| Anyone on the Wi-Fi, such as a guest or a hacked device | **Get the card code.** They can answer when a phone asks for the box's name, and show a false page. The code is in the address that the card opens, so the false page can read it as soon as someone scans the card or types the code. Then they can do everything the owner can. They can also see that a box is there and whether it was set up, and keep its page busy, which does not stop listening. |
| A guest who also saw the card or the box's screen during setup | Everything the owner can. Remove their device and make a new card code. |
| Someone with a connected device | Watch, and pause listening. They cannot start it again or change anything else without the code. An owner can remove their device in **Settings**. |
| Someone watching through the sharing service | Nothing on the box. They cannot pause it. |
| Someone on the Wi-Fi who can intercept traffic | Read what a phone reads, because the box does not encrypt it. They could also copy a phone's access and pause listening with it, until you remove that phone. During setup this includes the rounded place. They could change the page itself on its way to a phone, and so learn the code. |

The box looks for other devices that answer to its name, and warns during setup and in **Settings**. It stays for an hour after the last false answer. A guest could also set it off on purpose, as a nuisance. The warning cannot catch every case: a false answer can go to one phone only, and the box does not see that. It can also come too late.

**If you saw the warning, or do not trust someone who was on the Wi-Fi when you used the card:**

1. Do not use the card again yet. Find the other device and take it off the Wi-Fi, for example by changing the Wi-Fi password.
2. Make a fresh card at the box itself: delete `card.code` in the station's folder, `~/.local/state/backyard-wildlife`, and restart the box. Then print the new card there with `python -m backyard --card card.html`. **Make a new card code** and **Erase this box** in Settings are not enough. They work the new code out from the old one, so someone who has the old one and saw that request can do the same.
3. Connect with the new card and remove devices you do not know in **Settings**.

## When something is damaged or full

- **The settings cannot be read.** The microphone stays off and the box asks for everything again, also for the household's agreement. **It can then be reached from the Wi-Fi again, even if you had chosen no phones**, because setup needs that. The card code is still needed.
- **The box asks for agreement again.** It also does this after an update with a new consent text, because an agreement counts only for the text that was shown. It does not listen until then. Setup is open to the Wi-Fi for that time, even if you had chosen no phones. When you agree, sharing, sound clips, sound on phones, weather and bats are turned off first. You then test the microphone again, and the box listens only after the last step, also if the power went off in between. If agreeing fails halfway, the earlier agreement no longer counts either. If one of them cannot be turned off, the box does not listen. What was shared before stays online until you delete it.
- **The list of connected devices is damaged.** Every device has to connect again with the card.
- **The card code is damaged.** Nobody can connect, and an attached screen says so. If setup was finished, the box still listens, and unplugging it is the only way to stop it. On the screen, **No settings: why?** explains this. Delete `card.code` in the station's folder and restart the box. It then makes a new card.
- **The memory card is full or takes no changes.** Pausing and turning off phones work at once. Settings say when the box could not save that. It keeps trying, but after a restart before then the box is as it was before.
- **Making a new card or erasing fails halfway.** The page shows the new code and says to keep both cards. Try the new one first.

## The box's name

The address on the card, `yardchorus-XXXX.local`, works without any change to the router. The box answers for it only while phones may connect. Android before version 12 and some routers with separated or guest networks do not find such names. The number shown on the box's screen or in the router's list of devices works too, with `http://` in front and `:8780` behind it. Then type the card code.

## Without a screen and without phones

A box without a screen whose owner turns off watching on phones cannot be reached any more. The page warns about this first. Plug in a screen to reach it again.
