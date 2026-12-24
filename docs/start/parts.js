// A classic script lets the guide open directly from disk without a server.
const parts = [
  {
    name: "Raspberry Pi 4 Model B",
    purpose: "Runs the bird model and the browser.",
    alternative: "A newer Pi with 64-bit Linux can take its place.",
    status: "Should work",
    checked: "2026-12-23",
  },
  {
    name: "USB-C power supply",
    purpose: "The Pi 4 and its USB microphone use a 15 W supply (5 V at 3 A).",
    alternative: "Reuse a supply rated for your Pi model and accessories.",
    status: "Should work",
    checked: "2026-12-23",
  },
  {
    name: "32 GB microSD card",
    purpose: "Stores the operating system, bird model and log.",
    alternative: "You can use a drive that already boots your Pi.",
    status: "Should work",
    checked: "2026-12-23",
  },
  {
    name: "USB microphone",
    purpose: "Picks up calls for the listener.",
    alternative: "Reuse a USB microphone if Linux can capture 16-bit mono sound at 48 kHz through it.",
    status: "Should work",
    checked: "2026-12-23",
  },
  {
    name: "Keyboard and mouse",
    purpose: "Use these to enter commands and select birds on a monitor.",
    alternative: "You can substitute a wireless set with a USB receiver.",
    status: "Should work",
    checked: "2026-12-23",
  },
  {
    name: "Touchscreen (optional)",
    purpose: "Shows the birds and lets you tap a card.",
    alternative: "To use a TV or monitor instead, connect it to the Pi 4 with a micro-HDMI to HDMI cable.",
    status: "Should work",
    checked: "2026-12-23",
  },
];
