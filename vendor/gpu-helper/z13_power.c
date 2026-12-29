/* Restricted Z13 MP1 power requests through the privileged atomic ioctl. */
#include <sys/ioctl.h>
#include <stdio.h>
#include <stdlib.h>
#include <fcntl.h>
#include <unistd.h>
#include <stdint.h>
#include <errno.h>
#include <string.h>

struct z13_power_tx { uint32_t kind, selector, status, args[6]; };
#define Z13_POWER_TX _IOWR(0xb7, 0, struct z13_power_tx)

static int do_z13_power(int argc, char **argv)
{
    if (argc == 3 && strcmp(argv[2], "probe") == 0) {
        puts("z13-power-v1");
        return 0;
    }
    if (argc != 4) return 2;
    char *end = NULL;
    errno = 0;
    unsigned long op = strtoul(argv[2], &end, 0);
    if (errno || end == argv[2] || *end ||
        (op != 0x14 && op != 0x15 && op != 0x16 && op != 0x23)) return 2;
    errno = 0;
    unsigned long mw = strtoul(argv[3], &end, 10);
    if (errno || end == argv[3] || *end || mw < 1000 || mw > 120000) return 2;
    char board[128] = {0};
    FILE *f = fopen("/sys/class/dmi/id/board_name", "r");
    if (!f) return 3;
    int ok = fgets(board, sizeof(board), f) && strcmp(board, "GZ302EA\n") == 0;
    fclose(f);
    if (!ok) return 3;
    unsigned int cpu = 0;
    f = fopen("/sys/kernel/ryzen_smu_drv/codename", "r");
    if (!f) return 3;
    int parsed = fscanf(f, "%u", &cpu);
    fclose(f);
    if (parsed != 1 || cpu != 26) return 3;
    int fd = open("/dev/ryzen_smu", O_RDWR | O_CLOEXEC);
    if (fd < 0) return 3;
    struct z13_power_tx tx = { .kind = 1, .selector = (uint32_t)op };
    tx.args[0] = (uint32_t)mw;
    int rc = ioctl(fd, Z13_POWER_TX, &tx);
    int saved_errno = errno;
    close(fd);
    if (rc < 0) {
        fprintf(stderr, "ioctl_errno=%d\n", saved_errno);
        return 3;
    }
    printf("smu_status=%u arg0=%u\n", tx.status, tx.args[0]);
    return 0;
}
