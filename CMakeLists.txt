# ── USB Bridge ───────────────────────────────────────────────────────────────
#
# Add this block to the root CMakeLists.txt, alongside the other options
# at the top of the file:
#
#   option(SD2PSX_WITH_USB_BRIDGE "Build SD2PSX with live USB data bridge" OFF)
#
# Then add this subdirectory call alongside the other add_subdirectory() calls:
#
#   if (SD2PSX_WITH_USB_BRIDGE)
#       add_subdirectory(src/usb_bridge)
#   endif()
#
# And add to target_link_libraries for the main executable:
#
#   if (SD2PSX_WITH_USB_BRIDGE)
#       target_link_libraries(${TARGET_NAME} PRIVATE usb_bridge)
#       target_compile_definitions(${TARGET_NAME} PUBLIC WITH_USB_BRIDGE=1)
#   endif()
#
# Build with bridge enabled:
#   cmake -DSD2PSX_WITH_USB_BRIDGE=ON ..
#
# ─────────────────────────────────────────────────────────────────────────────

add_library(usb_bridge STATIC
    ${CMAKE_CURRENT_SOURCE_DIR}/usb_bridge.c
)

target_include_directories(usb_bridge
    PUBLIC
        ${CMAKE_CURRENT_SOURCE_DIR}
)

target_link_libraries(usb_bridge
    PRIVATE
        pico_stdlib
        tinyusb_device
        tinyusb_board
        sd2psx_common
)

# Point TinyUSB at our tusb_config.h
target_compile_definitions(usb_bridge
    PUBLIC
        CFG_TUSB_CONFIG_FILE="${CMAKE_CURRENT_SOURCE_DIR}/tusb_config.h"
)

if (SD2PSX_WITH_PSRAM)
    target_link_libraries(usb_bridge PRIVATE psram)
endif()
