/* Test helper for an isolated Gamescope headless session only. */
#include <libei.h>
#include <linux/input-event-codes.h>
#include <poll.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <unistd.h>

int main(int argc, char **argv)
{
    if (argc != 3 || !getenv("LIBEI_SOCKET")) return 2;
    struct ei *ctx = ei_new_sender(NULL);
    if (!ctx) return 3;
    ei_configure_name(ctx, "GHelper isolated pointer test");
    if (ei_setup_backend_socket(ctx, NULL) != 0) return 4;
    struct pollfd pfd = { .fd = ei_get_fd(ctx), .events = POLLIN };
    struct ei_device *device = NULL;
    bool ready = false;
    for (int i = 0; i < 30 && !ready; i++) {
        if (poll(&pfd, 1, 200) < 0) return 5;
        ei_dispatch(ctx);
        struct ei_event *event;
        while ((event = ei_get_event(ctx))) {
            switch (ei_event_get_type(event)) {
            case EI_EVENT_SEAT_ADDED:
                ei_seat_bind_capabilities(ei_event_get_seat(event),
                    EI_DEVICE_CAP_POINTER_ABSOLUTE, EI_DEVICE_CAP_BUTTON, NULL);
                break;
            case EI_EVENT_DEVICE_ADDED:
                if (ei_device_has_capability(ei_event_get_device(event), EI_DEVICE_CAP_POINTER_ABSOLUTE) &&
                    ei_device_has_capability(ei_event_get_device(event), EI_DEVICE_CAP_BUTTON))
                    device = ei_device_ref(ei_event_get_device(event));
                break;
            case EI_EVENT_DEVICE_RESUMED:
                if (device && ei_event_get_device(event) == device) {
                    ei_device_start_emulating(device, 1);
                    ready = true;
                }
                break;
            default: break;
            }
            ei_event_unref(event);
        }
    }
    if (!ready) return 6;
    uint64_t now = ei_now(ctx);
    ei_device_pointer_motion_absolute(device, atof(argv[1]), atof(argv[2]));
    ei_device_frame(device, now);
    ei_device_button_button(device, BTN_LEFT, true);
    ei_device_frame(device, now + 1000);
    ei_device_button_button(device, BTN_LEFT, false);
    ei_device_frame(device, now + 2000);
    ei_dispatch(ctx);
    usleep(100000);
    ei_device_unref(device);
    ei_unref(ctx);
    return 0;
}
