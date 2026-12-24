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

Watching on phones is a question in the last step. Sound on phones and sharing outside the home are not part of setup. Both are off, and both are in **Settings** afterwards.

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
- The code never travels. The page uses it to sign each answer, and each signature works once.
- A connected device alone can only watch. Each change needs the code again.
- Setup closes when it is finished. The box then refuses every setup request until an owner opens it again with the card.

What other people could do:

| Who | What they can do |
| --- | --- |
| A neighbor outside the Wi-Fi | Nothing |
| A guest on the Wi-Fi | See that a box is there and whether it was set up. They can keep the page busy, which does not stop listening. |
| A guest who also saw the card or the box's screen during setup | Everything the owner can. Remove their device and make a new card code. |
| Someone on the Wi-Fi who can intercept traffic | Read what a phone reads, because the box does not encrypt it. During setup this includes the rounded place. They could change the page itself on its way to a phone, and so learn the code. |

## The box's name

The address on the card, `yardchorus-XXXX.local`, works without any change to the router. The box answers for it only while phones may connect. Android before version 12 and some routers with separated or guest networks do not find such names. The number shown on the box's screen or in the router's list of devices works too, with `http://` in front and `:8780` behind it. Then type the card code.

## Without a screen and without phones

A box without a screen whose owner turns off watching on phones cannot be reached any more. The page warns about this first. Plug in a screen to reach it again.
