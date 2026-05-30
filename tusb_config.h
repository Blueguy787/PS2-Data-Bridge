#pragma once

/**
 * tusb_config.h
 * TinyUSB configuration for SD2PSX USB bridge.
 * CDC device only — one interface, one endpoint pair.
 */

/* ── MCU / board ────────────────────────────────────────────────────────── */
#define CFG_TUSB_MCU            OPT_MCU_RP2040
#define CFG_TUSB_OS             OPT_OS_NONE      /* bare-metal, no RTOS   */
#define CFG_TUSB_DEBUG          0

/* ── Device stack ───────────────────────────────────────────────────────── */
#define CFG_TUD_ENABLED         1

/* Use RP2040 USB controller on bus */
#define CFG_TUSB_RHPORT0_MODE   OPT_MODE_DEVICE

/* ── CDC ────────────────────────────────────────────────────────────────── */
#define CFG_TUD_CDC             1
#define CFG_TUD_CDC_RX_BUFSIZE  512
#define CFG_TUD_CDC_TX_BUFSIZE  512

/* No other classes needed */
#define CFG_TUD_HID             0
#define CFG_TUD_MSC             0
#define CFG_TUD_MIDI            0
#define CFG_TUD_VENDOR          0
