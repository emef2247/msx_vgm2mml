/* Minimal VGM -> WAV renderer using the Nuked OPL3 core
 * (nukedopl3.c from the libvgm tree).  Handles only the command
 * subset the OPL3 probe / WS-sweep generators emit:
 * 0x5E/0x5F (YMF262 write port 0/1), 0x61/0x62/0x63/0x70-0x7F
 * (waits), 0x66 (end).
 * Usage: render_nuked in.vgm out.wav scale
 *        render_nuked in.vgm scan        (print peak only)
 * Output: 44100 Hz 16-bit stereo WAV; int32 core samples are
 * multiplied by the given fixed scale so relative levels are
 * preserved across files rendered with the same scale. */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stdint.h>
#include "nukedopl3_int.h"

static opl3_chip chip;
static int32_t *buf;          /* interleaved L/R frames */
static size_t nframes, cap;
static int32_t peak;

static void push_frames(int n)
{
    int32_t frame[2];
    for (int i = 0; i < n; i++) {
        NOPL3_GenerateResampled(&chip, frame);
        if (nframes == cap) {
            cap = cap ? cap * 2 : 1 << 20;
            buf = realloc(buf, cap * 2 * sizeof(int32_t));
            if (!buf) { fprintf(stderr, "oom\n"); exit(1); }
        }
        buf[nframes * 2] = frame[0];
        buf[nframes * 2 + 1] = frame[1];
        int32_t a = frame[0] < 0 ? -frame[0] : frame[0];
        int32_t b = frame[1] < 0 ? -frame[1] : frame[1];
        if (a > peak) peak = a;
        if (b > peak) peak = b;
        nframes++;
    }
}

static void wav_write(const char *path, double scale)
{
    FILE *f = fopen(path, "wb");
    if (!f) { perror("fopen out"); exit(1); }
    uint32_t databytes = (uint32_t)(nframes * 2 * 2);
    fwrite("RIFF", 1, 4, f);
    uint32_t v = 36 + databytes; fwrite(&v, 4, 1, f);
    fwrite("WAVEfmt ", 1, 8, f);
    v = 16; fwrite(&v, 4, 1, f);
    uint16_t u = 1; fwrite(&u, 2, 1, f);          /* PCM */
    u = 2; fwrite(&u, 2, 1, f);                   /* stereo */
    v = 44100; fwrite(&v, 4, 1, f);
    v = 44100 * 4; fwrite(&v, 4, 1, f);
    u = 4; fwrite(&u, 2, 1, f);
    u = 16; fwrite(&u, 2, 1, f);
    fwrite("data", 1, 4, f);
    fwrite(&databytes, 4, 1, f);
    for (size_t i = 0; i < nframes * 2; i++) {
        double d = buf[i] * scale;
        if (d > 32767) d = 32767;
        if (d < -32768) d = -32768;
        int16_t s = (int16_t)d;
        fwrite(&s, 2, 1, f);
    }
    fclose(f);
}

int main(int argc, char **argv)
{
    if (argc < 3) { fprintf(stderr, "usage: %s in.vgm out.wav|scan [scale]\n", argv[0]); return 1; }
    FILE *f = fopen(argv[1], "rb");
    if (!f) { perror("fopen in"); return 1; }
    fseek(f, 0, SEEK_END);
    long sz = ftell(f);
    fseek(f, 0, SEEK_SET);
    uint8_t *raw = malloc(sz);
    if (fread(raw, 1, sz, f) != (size_t)sz) { fprintf(stderr, "short read\n"); return 1; }
    fclose(f);
    if (memcmp(raw, "Vgm ", 4) != 0) { fprintf(stderr, "not a VGM\n"); return 1; }
    uint32_t off;
    memcpy(&off, raw + 0x34, 4);
    size_t p = off ? 0x34 + off : 0x40;

    memset(&chip, 0, sizeof(chip));
    NOPL3_Reset(&chip, 14318180, 44100);

    int done = 0;
    while (!done && p < (size_t)sz) {
        uint8_t c = raw[p++];
        if (c == 0x66) done = 1;
        else if (c == 0x5E || c == 0x5F) {
            uint16_t reg = raw[p];
            uint8_t data = raw[p + 1];
            p += 2;
            if (c == 0x5F) reg |= 0x100;
            NOPL3_WriteRegBuffered(&chip, reg, data);
        }
        else if (c == 0x61) { int n = raw[p] | (raw[p + 1] << 8); p += 2; push_frames(n); }
        else if (c == 0x62) push_frames(735);
        else if (c == 0x63) push_frames(882);
        else if (c >= 0x70 && c <= 0x7F) push_frames((c & 0xF) + 1);
        else { fprintf(stderr, "unsupported command 0x%02X at %zu\n", c, p - 1); return 1; }
    }
    printf("%s frames=%zu peak=%d\n", argv[1], nframes, peak);
    if (strcmp(argv[2], "scan") != 0) {
        double scale = argc > 3 ? atof(argv[3]) : 1.0;
        wav_write(argv[2], scale);
    }
    return 0;
}
