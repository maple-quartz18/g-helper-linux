/* Restricted Strix Halo iGPU CO setter. The kernel serializes each ioctl. */
#include <sys/ioctl.h>
#include <stdio.h>
#include <stdlib.h>
#include <fcntl.h>
#include <unistd.h>
#include <stdint.h>
#include <errno.h>
#include <limits.h>
#include <string.h>

struct z13_smu_tx {
    uint32_t kind, selector, status, args[6];
};
#define Z13_SMU_TX _IOWR(0xb7, 0, struct z13_smu_tx)

static int do_z13_igpu_co(int argc, char **argv)
{
    if (argc == 3 && strcmp(argv[2], "probe") == 0) {
        puts("z13-igpu-co-v1");
        return 0;
    }
    if (argc != 3) return 2;
    char *end = NULL;
    errno = 0;
    long offset = strtol(argv[2], &end, 10);
    if (errno || end == argv[2] || *end || offset < -30 || offset > 0) return 2;
    char board[128] = {0};
    FILE *board_file = fopen("/sys/class/dmi/id/board_name", "r");
    if (!board_file) return 3;
    int board_ok = fgets(board, sizeof(board), board_file) != NULL &&
                   strcmp(board, "GZ302EA\n") == 0;
    fclose(board_file);
    if (!board_ok) return 3;
    FILE *codename = fopen("/sys/kernel/ryzen_smu_drv/codename", "r");
    unsigned int cpu = 0;
    if (!codename) return 3;
    int parsed = fscanf(codename, "%u", &cpu);
    fclose(codename);
    if (parsed != 1 || cpu != 26) return 3;
    int fd = open("/dev/ryzen_smu", O_RDWR | O_CLOEXEC);
    if (fd < 0) return 3;
    struct z13_smu_tx tx = { .kind = 0, .selector = 0x1f };
    tx.args[0] = (uint16_t)(int16_t)offset;
    int rc = ioctl(fd, Z13_SMU_TX, &tx);
    int saved_errno = errno;
    close(fd);
    if (rc < 0) {
        fprintf(stderr, "ioctl_errno=%d\n", saved_errno);
        return 3;
    }
    printf("smu_status=%u arg0=%u\n", tx.status, tx.args[0]);
    return 0; /* Firmware status is returned explicitly to the caller. */
}
