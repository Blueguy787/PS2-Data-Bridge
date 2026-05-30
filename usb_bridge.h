#pragma once

/**
 * usb_bridge.h
 * 
 * Live USB-C data bridge for SD2PSX.
 * Allows a PC to read/write the emulated memory card in real-time
 * while the console is running, via a simple binary protocol over CDC serial.
 *
 * Runs on core 0 alongside debug_task(), ps1_task(), ps2_task().
 * Never touches core 1 or the SIO bus.
 * All PSRAM access goes through the existing critical_section — thread safe.
 */

#include <stdint.h>
#include <stdbool.h>
#include <stddef.h>

/* ── Protocol constants ─────────────────────────────────────────────────── */

#define USB_BRIDGE_MAGIC        0x5D   /* 'SD2PSX' marker byte */
#define USB_BRIDGE_VERSION      0x01

/* Commands (host → device) */
#define USB_BRIDGE_CMD_READ     0x01   /* read N bytes from card at addr */
#define USB_BRIDGE_CMD_WRITE    0x02   /* write N bytes to card at addr  */
#define USB_BRIDGE_CMD_FLUSH    0x03   /* flush PSRAM → SD card          */
#define USB_BRIDGE_CMD_STATUS   0x04   /* query device status            */

/* Responses (device → host) */
#define USB_BRIDGE_RSP_OK       0xA0
#define USB_BRIDGE_RSP_ERR      0xA1
#define USB_BRIDGE_RSP_BUSY     0xA2   /* card is mid-transaction        */

/* Packet layout:
 *   [1B magic][1B cmd][3B addr][2B len][NB data][1B checksum]
 *   magic    = USB_BRIDGE_MAGIC
 *   cmd      = one of USB_BRIDGE_CMD_*
 *   addr     = 24-bit byte address into card image (big-endian)
 *   len      = payload length in bytes, 0..USB_BRIDGE_MAX_PAYLOAD
 *   data     = present for WRITE; absent for READ/FLUSH/STATUS
 *   checksum = XOR of all preceding bytes in packet
 */

#define USB_BRIDGE_HEADER_SIZE  7      /* magic+cmd+addr(3)+len(2)       */
#define USB_BRIDGE_MAX_PAYLOAD  512    /* max bytes per transaction       */
#define USB_BRIDGE_MAX_PACKET   (USB_BRIDGE_HEADER_SIZE + USB_BRIDGE_MAX_PAYLOAD + 1)

/* ── Card address limits ────────────────────────────────────────────────── */

#define USB_BRIDGE_PS1_CARD_SIZE  (128 * 1024)          /*  128 KB */
#define USB_BRIDGE_PS2_CARD_SIZE  (8 * 1024 * 1024)     /*    8 MB */

/* ── Public API ─────────────────────────────────────────────────────────── */

/**
 * usb_bridge_init()
 * Call once from main(), after psram_init(), before the task loop.
 * Initialises TinyUSB in CDC device mode.
 */
void usb_bridge_init(void);

/**
 * usb_bridge_task()
 * Call every iteration of the core 0 task loop (alongside debug_task()).
 * Non-blocking — returns immediately if no USB data is waiting.
 */
void usb_bridge_task(void);

/**
 * usb_bridge_notify_card_busy()
 * Call from ps1/ps2 card manager when a console transaction is in progress.
 * The bridge will respond USB_BRIDGE_RSP_BUSY to any write requests
 * during this window instead of touching PSRAM mid-transaction.
 */
void usb_bridge_notify_card_busy(bool busy);

/**
 * usb_bridge_has_pending_write()
 * Returns true if a USB write was received and not yet flushed to SD.
 * Used by ps1_deinit/ps2_deinit to drain before multicore_reset_core1().
 */
bool usb_bridge_has_pending_write(void);
