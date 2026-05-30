/* ─────────────────────────────────────────────────────────────────────────
 * main.c changes — add USB bridge to the task loops
 * These are the ONLY changes needed in main.c
 * ───────────────────────────────────────────────────────────────────────── */

/* 1. Add this include near the top of main.c, alongside the other includes */
#ifdef WITH_USB_BRIDGE
#include "usb_bridge/usb_bridge.h"
#endif


/* 2. Call usb_bridge_init() once, after psram_init() in main() */

    settings_init();
#if WITH_PSRAM
    psram_init();
#endif
#ifdef WITH_USB_BRIDGE
    usb_bridge_init();      /* <-- ADD THIS */
#endif
    game_db_init();


/* 3. Add usb_bridge_task() to the PS2 task loop */

        do {
            debug_task();
#ifdef WITH_USB_BRIDGE
            usb_bridge_task();   /* <-- ADD THIS */
#endif
        } while(ps2_task());


/* 4. Add usb_bridge_task() to the PS1 task loop */

        do {
            debug_task();
#ifdef WITH_USB_BRIDGE
            usb_bridge_task();   /* <-- ADD THIS */
#endif
        } while(ps1_task());


/* ─────────────────────────────────────────────────────────────────────────
 * ps2_deinit() change — drain pending bridge writes before core1 reset
 * ───────────────────────────────────────────────────────────────────────── */

void ps2_deinit(void) {
    ps2_memory_card_exit();
    while (ps2_mc_data_interface_write_occured())
        ps2_mc_data_interface_task();
#ifdef WITH_USB_BRIDGE
    /* drain any USB write that arrived before we shut down */
    while (usb_bridge_has_pending_write())
        usb_bridge_task();
#endif
    multicore_reset_core1();
    ps2_cardman_close();
    ps2_memory_card_unload();
}


/* ─────────────────────────────────────────────────────────────────────────
 * ps1_deinit() change — same drain pattern
 * ───────────────────────────────────────────────────────────────────────── */

void ps1_deinit(void) {
    ps1_memory_card_exit();
    while(ps1_dirty_activity)
        ps1_dirty_task();
#ifdef WITH_USB_BRIDGE
    while (usb_bridge_has_pending_write())
        usb_bridge_task();
#endif
    ps1_cardman_close();
    multicore_reset_core1();
    ps1_memory_card_unload();
}
