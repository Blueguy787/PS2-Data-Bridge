/**
 * usb_bridge.c
 *
 * Live USB-C data bridge for SD2PSX.
 *
 * Runs entirely on core 0. Never touches core 1 or the SIO bus.
 * PSRAM access is safe — psram.c uses a critical_section internally.
 * Dirty flushing goes through ps1_dirty / ps2_dirty — same path as
 * console-side writes, so SD commits are handled identically.
 *
 * Protocol (host → device):
 *   [1B magic][1B cmd][3B addr BE][2B len BE][NB data][1B xor-checksum]
 *
 * Protocol (device → host):
 *   [1B response][optional data for READ][1B xor-checksum]
 */

#include "usb_bridge.h"

#include <stdio.h>
#include <string.h>

#include "tusb.h"
#include "pico/stdlib.h"
#include "settings.h"

/*
 * PS1 and PS2 each have their own PSRAM implementation but expose identical
 * function signatures: psram_read(addr, buf, sz) / psram_write(addr, buf, sz)
 * We cannot include both headers (duplicate symbols), so we declare the
 * functions we need directly. The linker resolves to whichever object file
 * is active for the current build variant.
 */
#ifdef WITH_PSRAM
extern void psram_read (uint32_t addr, void *buf, size_t sz);
extern void psram_write(uint32_t addr, void *buf, size_t sz);
#endif

/* Dirty tracking */
#include "ps1/ps1_dirty.h"
#include "ps2/ps2_dirty.h"

/* PS1 card image lives in bigmem — we need to mirror writes there too */
#include "bigmem.h"

#include "debug.h"

/* ── Internal state ─────────────────────────────────────────────────────── */

static bool    bridge_card_busy     = false;
static bool    bridge_pending_write = false;

/* Receive buffer — accumulate bytes until we have a full packet */
static uint8_t rx_buf[USB_BRIDGE_MAX_PACKET];
static size_t  rx_len = 0;

/* Scratch buffer for PSRAM reads */
static uint8_t data_buf[USB_BRIDGE_MAX_PAYLOAD];

/* ── USB descriptors ────────────────────────────────────────────────────── */

static const tusb_desc_device_t desc_device = {
    .bLength            = sizeof(tusb_desc_device_t),
    .bDescriptorType    = TUSB_DESC_DEVICE,
    .bcdUSB             = 0x0200,
    .bDeviceClass       = TUSB_CLASS_MISC,
    .bDeviceSubClass    = MISC_SUBCLASS_COMMON,
    .bDeviceProtocol    = MISC_PROTOCOL_IAD,
    .bMaxPacketSize0    = CFG_TUD_ENDPOINT0_SIZE,
    .idVendor           = 0x2E8A,
    .idProduct          = 0x000A,
    .bcdDevice          = 0x0100,
    .iManufacturer      = 0x01,
    .iProduct           = 0x02,
    .iSerialNumber      = 0x03,
    .bNumConfigurations = 0x01,
};

static const char *string_desc[] = {
    (const char[]){0x09, 0x04},
    "SD2PSX",
    "SD2PSX USB Bridge",
    "000001",
};

#define CONFIG_TOTAL_LEN  (TUD_CONFIG_DESC_LEN + TUD_CDC_DESC_LEN)
#define EPNUM_CDC_NOTIF   0x81
#define EPNUM_CDC_OUT     0x02
#define EPNUM_CDC_IN      0x82

static const uint8_t desc_configuration[] = {
    TUD_CONFIG_DESCRIPTOR(1, 2, 0, CONFIG_TOTAL_LEN, 0x00, 100),
    TUD_CDC_DESCRIPTOR(0, 4, EPNUM_CDC_NOTIF, 8, EPNUM_CDC_OUT, EPNUM_CDC_IN, 64),
};

const uint8_t *tud_descriptor_device_cb(void) {
    return (const uint8_t *)&desc_device;
}

const uint8_t *tud_descriptor_configuration_cb(uint8_t index) {
    (void)index;
    return desc_configuration;
}

const uint16_t *tud_descriptor_string_cb(uint8_t index, uint16_t langid) {
    (void)langid;
    static uint16_t desc_str[32];
    uint8_t chr_count;

    if (index == 0) {
        memcpy(&desc_str[1], string_desc[0], 2);
        chr_count = 1;
    } else {
        if (index >= sizeof(string_desc) / sizeof(string_desc[0]))
            return NULL;
        const char *str = string_desc[index];
        chr_count = (uint8_t)strlen(str);
        if (chr_count > 31) chr_count = 31;
        for (uint8_t i = 0; i < chr_count; i++)
            desc_str[1 + i] = str[i];
    }
    desc_str[0] = (uint16_t)((TUSB_DESC_STRING << 8) | (2 * chr_count + 2));
    return desc_str;
}

/* ── Checksum ───────────────────────────────────────────────────────────── */

static uint8_t xor_checksum(const uint8_t *buf, size_t len) {
    uint8_t cs = 0;
    for (size_t i = 0; i < len; i++) cs ^= buf[i];
    return cs;
}

/* ── Response helpers ───────────────────────────────────────────────────── */

static void send_response(uint8_t rsp, const uint8_t *data, size_t data_len) {
    uint8_t out[USB_BRIDGE_MAX_PAYLOAD + 2];
    out[0] = rsp;
    if (data && data_len > 0)
        memcpy(out + 1, data, data_len);
    out[1 + data_len] = xor_checksum(out, 1 + data_len);
    tud_cdc_write(out, 2 + data_len);
    tud_cdc_write_flush();
}

static void send_ok(void)   { send_response(USB_BRIDGE_RSP_OK,   NULL, 0); }
static void send_err(void)  { send_response(USB_BRIDGE_RSP_ERR,  NULL, 0); }
static void send_busy(void) { send_response(USB_BRIDGE_RSP_BUSY, NULL, 0); }

/* ── Dirty marking ──────────────────────────────────────────────────────── */

/*
 * After a USB write, mark affected sectors dirty so the existing
 * ps1_dirty_task() / ps2_dirty_task() flush them to SD on the next
 * task loop iteration — exactly the same path as a console write.
 *
 * PS1: sector = 128 bytes, reads from bigmem.ps1.card_image
 *      We must mirror the write there as well as PSRAM.
 * PS2: sector = 512 bytes, reads from PSRAM directly.
 */
static void bridge_mark_dirty(uint32_t addr, size_t len) {
    if (settings_get_mode(true) == MODE_PS1) {
        /*
         * PS1 dirty reads from bigmem.ps1.card_image, not PSRAM.
         * Mirror the write into that buffer first, then mark sectors.
         */
        uint32_t card_size = sizeof(bigmem.ps1.card_image);
        if (addr >= card_size) return;
        size_t safe_len = len;
        if (addr + safe_len > card_size)
            safe_len = card_size - addr;

#ifdef WITH_PSRAM
        /* Read back from PSRAM into the card_image mirror */
        /* blocking read — mirrors how ps1_dirty_task reads from card_image */
        ps1_dirty_lock();
        psram_read(addr, &bigmem.ps1.card_image[addr], safe_len);
        ps1_dirty_unlock();
#endif

        /* Mark each 128-byte sector that was touched */
        uint32_t sector_start = addr / 128;
        uint32_t sector_end   = (addr + safe_len - 1) / 128;
        ps1_dirty_lock();
        for (uint32_t s = sector_start; s <= sector_end; s++)
            ps1_dirty_mark(s);
        ps1_dirty_lockout_renew();
        ps1_dirty_unlock();

    } else {
        /* PS2: mark each 512-byte sector that was touched */
        uint32_t sector_start = addr / 512;
        uint32_t sector_end   = (addr + len - 1) / 512;
        ps2_dirty_lock();
        for (uint32_t s = sector_start; s <= sector_end; s++)
            ps2_dirty_mark(s);
        ps2_dirty_lockout_renew();
        ps2_dirty_unlock();
    }
}

/* ── Packet processor ───────────────────────────────────────────────────── */

static void process_packet(void) {
    if (rx_len < USB_BRIDGE_HEADER_SIZE + 1) {
        send_err();
        return;
    }

    uint8_t  magic = rx_buf[0];
    uint8_t  cmd   = rx_buf[1];
    uint32_t addr  = ((uint32_t)rx_buf[2] << 16)
                   | ((uint32_t)rx_buf[3] << 8)
                   |  (uint32_t)rx_buf[4];
    uint16_t len   = ((uint16_t)rx_buf[5] << 8) | rx_buf[6];

    if (magic != USB_BRIDGE_MAGIC) { send_err(); return; }
    if (len > USB_BRIDGE_MAX_PAYLOAD) { send_err(); return; }

    size_t  packet_body_len = USB_BRIDGE_HEADER_SIZE
                            + (cmd == USB_BRIDGE_CMD_WRITE ? len : 0);
    uint8_t expected_cs = xor_checksum(rx_buf, packet_body_len);
    uint8_t received_cs = rx_buf[packet_body_len];
    if (expected_cs != received_cs) {
        DPRINTF("usb_bridge: checksum mismatch exp=%02X got=%02X\n",
                expected_cs, received_cs);
        send_err();
        return;
    }

    switch (cmd) {

        case USB_BRIDGE_CMD_STATUS: {
            uint8_t status[2] = {
                USB_BRIDGE_VERSION,
                bridge_card_busy ? 0x01 : 0x00,
            };
            send_response(USB_BRIDGE_RSP_OK, status, sizeof(status));
            break;
        }

        case USB_BRIDGE_CMD_READ: {
            if (len == 0 || len > USB_BRIDGE_MAX_PAYLOAD) { send_err(); break; }
#ifdef WITH_PSRAM
            psram_read(addr, data_buf, len);
            send_response(USB_BRIDGE_RSP_OK, data_buf, len);
#else
            send_err();
#endif
            break;
        }

        case USB_BRIDGE_CMD_WRITE: {
            if (bridge_card_busy) { send_busy(); break; }
            if (len == 0 || len > USB_BRIDGE_MAX_PAYLOAD) { send_err(); break; }
#ifdef WITH_PSRAM
            uint8_t *payload = rx_buf + USB_BRIDGE_HEADER_SIZE;

            /* 1. Write to PSRAM (protected by internal critical_section) */
            psram_write(addr, payload, len);

            /* 2. Mirror into bigmem + mark dirty sectors for SD flush */
            bridge_mark_dirty(addr, len);

            bridge_pending_write = true;
            send_ok();
#else
            send_err();
#endif
            break;
        }

        case USB_BRIDGE_CMD_FLUSH: {
            /*
             * Host signals it's done writing. The dirty sectors are already
             * marked — ps1_dirty_task() / ps2_dirty_task() in the main loop
             * will flush them to SD on the next iteration. Nothing more to
             * do here except acknowledge and clear the pending flag.
             *
             * The lockout timer (100ms) is already set by bridge_mark_dirty()
             * so the dirty task will wait for the console to go quiet before
             * committing — same behaviour as a real console write.
             */
            bridge_pending_write = false;
            send_ok();
            break;
        }

        default:
            send_err();
            break;
    }
}

/* ── Packet accumulator ─────────────────────────────────────────────────── */

static void accumulate_and_dispatch(void) {
    uint32_t available = tud_cdc_available();
    if (available == 0) return;

    size_t space = sizeof(rx_buf) - rx_len;
    if (available > space) available = (uint32_t)space;

    rx_len += tud_cdc_read(rx_buf + rx_len, available);

    if (rx_len < USB_BRIDGE_HEADER_SIZE) return;

    if (rx_buf[0] != USB_BRIDGE_MAGIC) {
        DPRINTF("usb_bridge: bad magic %02X, resyncing\n", rx_buf[0]);
        rx_len = 0;
        return;
    }

    uint8_t  cmd      = rx_buf[1];
    uint16_t len      = ((uint16_t)rx_buf[5] << 8) | rx_buf[6];
    size_t   expected = USB_BRIDGE_HEADER_SIZE + 1;
    if (cmd == USB_BRIDGE_CMD_WRITE) expected += len;

    if (rx_len < expected) return;

    process_packet();
    rx_len = 0;
}

/* ── Public API ─────────────────────────────────────────────────────────── */

void usb_bridge_init(void) {
    DPRINTF("usb_bridge: init\n");
    tusb_init();
}

void usb_bridge_task(void) {
    tud_task();
    if (tud_cdc_connected())
        accumulate_and_dispatch();
}

void usb_bridge_notify_card_busy(bool busy) {
    bridge_card_busy = busy;
}

bool usb_bridge_has_pending_write(void) {
    return bridge_pending_write;
}
