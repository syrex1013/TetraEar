/*
 * Native TEA1 reduced-key (32-bit) search engine.
 *
 * TEA1 keystream generator constants and round structure come from the public
 * TETRA:BURST reference implementation by Midnight Blue:
 *   https://github.com/MidnightBlueLabs/TETRA_crypto (tea1.c, Apache-2.0)
 * The table-driven search loop follows the approach of sq5bpf/teatime.
 *
 * The 80-bit TEA1 key is compressed by tea1_init_key_register() into a 32-bit
 * register (CVE-2022-24402), so only 2^32 key registers are possible.
 */

#include <stdint.h>
#include <stddef.h>

#ifdef _WIN32
#define TEA1_EXPORT __declspec(dllexport)
#else
#define TEA1_EXPORT __attribute__((visibility("default")))
#endif

static const uint16_t LUT_A[8] = {
    0xDA86, 0x85E9, 0x29B5, 0x2BC6, 0x8C6B, 0x974C, 0xC671, 0x93E2
};
static const uint16_t LUT_B[8] = {
    0x85D6, 0x791A, 0xE985, 0xC671, 0x2B9C, 0xEC92, 0xC62B, 0x9C47
};
static const uint8_t SBOX[256] = {
    0x9B, 0xF8, 0x3B, 0x72, 0x75, 0x62, 0x88, 0x22, 0xFF, 0xA6, 0x10, 0x4D, 0xA9, 0x97, 0xC3, 0x7B,
    0x9F, 0x78, 0xF3, 0xB6, 0xA0, 0xCC, 0x17, 0xAB, 0x4A, 0x41, 0x8D, 0x89, 0x25, 0x87, 0xD3, 0xE3,
    0xCE, 0x47, 0x35, 0x2C, 0x6D, 0xFC, 0xE7, 0x6A, 0xB8, 0xB7, 0xFA, 0x8B, 0xCD, 0x74, 0xEE, 0x11,
    0x23, 0xDE, 0x39, 0x6C, 0x1E, 0x8E, 0xED, 0x30, 0x73, 0xBE, 0xBB, 0x91, 0xCA, 0x69, 0x60, 0x49,
    0x5F, 0xB9, 0xC0, 0x06, 0x34, 0x2A, 0x63, 0x4B, 0x90, 0x28, 0xAC, 0x50, 0xE4, 0x6F, 0x36, 0xB0,
    0xA4, 0xD2, 0xD4, 0x96, 0xD5, 0xC9, 0x66, 0x45, 0xC5, 0x55, 0xDD, 0xB2, 0xA1, 0xA8, 0xBF, 0x37,
    0x32, 0x2B, 0x3E, 0xB5, 0x5C, 0x54, 0x67, 0x92, 0x56, 0x4C, 0x20, 0x6B, 0x42, 0x9D, 0xA7, 0x58,
    0x0E, 0x52, 0x68, 0x95, 0x09, 0x7F, 0x59, 0x9C, 0x65, 0xB1, 0x64, 0x5E, 0x4F, 0xBA, 0x81, 0x1C,
    0xC2, 0x0C, 0x02, 0xB4, 0x31, 0x5B, 0xFD, 0x1D, 0x0A, 0xC8, 0x19, 0x8F, 0x83, 0x8A, 0xCF, 0x33,
    0x9E, 0x3A, 0x80, 0xF2, 0xF9, 0x76, 0x26, 0x44, 0xF1, 0xE2, 0xC4, 0xF5, 0xD6, 0x51, 0x46, 0x07,
    0x14, 0x61, 0xF4, 0xC1, 0x24, 0x7A, 0x94, 0x27, 0x00, 0xFB, 0x04, 0xDF, 0x1F, 0x93, 0x71, 0x53,
    0xEA, 0xD8, 0xBD, 0x3D, 0xD0, 0x79, 0xE6, 0x7E, 0x4E, 0x9A, 0xD7, 0x98, 0x1B, 0x05, 0xAE, 0x03,
    0xC7, 0xBC, 0x86, 0xDB, 0x84, 0xE8, 0xD1, 0xF7, 0x16, 0x21, 0x6E, 0xE5, 0xCB, 0xA3, 0x1A, 0xEC,
    0xA2, 0x7D, 0x18, 0x85, 0x48, 0xDA, 0xAA, 0xF0, 0x08, 0xC6, 0x40, 0xAD, 0x57, 0x0D, 0x29, 0x82,
    0x7C, 0xE9, 0x8C, 0xFE, 0xDC, 0x0F, 0x2D, 0x3C, 0x2E, 0xF6, 0x15, 0x2F, 0xAF, 0xE1, 0xEB, 0x3F,
    0x99, 0x43, 0x13, 0x0B, 0xE0, 0xA5, 0x12, 0x77, 0x5D, 0xB3, 0x38, 0xD9, 0xEF, 0x5A, 0x01, 0x70
};

static uint8_t g_lutA[65536];
static uint8_t g_lutB[65536];
static uint8_t g_reord[256];
static int g_tables_ready = 0;

static uint8_t state_word_to_byte(uint16_t wSt, const uint16_t *lut)
{
    uint8_t st0 = (uint8_t)wSt;
    uint8_t st1 = (uint8_t)(wSt >> 8);
    uint8_t out = 0;
    for (int i = 0; i < 8; i++) {
        uint8_t dist = (uint8_t)(((st0 >> 7) & 1) | ((st0 << 1) & 2) | ((st1 << 1) & 12));
        if (lut[i] & (1u << dist)) out |= (uint8_t)(1u << i);
        st0 = (uint8_t)((st0 >> 1) | (st0 << 7));
        st1 = (uint8_t)((st1 >> 1) | (st1 << 7));
    }
    return out;
}

static uint8_t reorder_byte(uint8_t b)
{
    uint8_t out = 0;
    out |= (uint8_t)((b << 6) & 0x40);
    out |= (uint8_t)((b << 1) & 0x20);
    out |= (uint8_t)((b << 2) & 0x08);
    out |= (uint8_t)((b >> 3) & 0x14);
    out |= (uint8_t)((b >> 2) & 0x01);
    out |= (uint8_t)((b >> 5) & 0x02);
    out |= (uint8_t)((b << 4) & 0x80);
    return out;
}

TEA1_EXPORT void tea1_native_init(void)
{
    if (g_tables_ready) return;
    for (uint32_t w = 0; w < 65536; w++) {
        g_lutA[w] = state_word_to_byte((uint16_t)w, LUT_A);
        g_lutB[w] = state_word_to_byte((uint16_t)w, LUT_B);
    }
    for (uint32_t b = 0; b < 256; b++) g_reord[b] = reorder_byte((uint8_t)b);
    g_tables_ready = 1;
}

static inline uint64_t expand_iv(uint32_t short_iv)
{
    uint32_t x = short_iv ^ 0x96724FA1u;
    x = (x << 8) | (x >> 24);
    uint64_t iv = ((uint64_t)short_iv << 32) | x;
    return (iv >> 8) | (iv << 56);
}

static inline int match_key(uint32_t key, uint64_t eiv1, uint64_t eiv2,
                            const uint8_t *target, int nbytes, int two_frame)
{
    uint64_t iv1 = eiv1, iv2 = eiv2;
    uint32_t kr = key;
    uint32_t rounds = 54;
    for (int i = 0; i < nbytes; i++) {
        for (uint32_t j = 0; j < rounds; j++) {
            uint8_t s = SBOX[((kr >> 24) ^ kr) & 0xff];
            kr = (kr << 8) | s;
            uint64_t q = iv1;
            uint8_t n = (uint8_t)(g_lutB[(q >> 40) & 0xffff] ^ (q >> 56) ^ g_reord[(q >> 32) & 0xff] ^ s);
            iv1 = ((q << 8) ^ ((uint64_t)g_lutA[(q >> 8) & 0xffff] << 32)) | n;
            if (two_frame) {
                q = iv2;
                n = (uint8_t)(g_lutB[(q >> 40) & 0xffff] ^ (q >> 56) ^ g_reord[(q >> 32) & 0xff] ^ s);
                iv2 = ((q << 8) ^ ((uint64_t)g_lutA[(q >> 8) & 0xffff] << 32)) | n;
            }
        }
        uint8_t k1 = (uint8_t)(iv1 >> 56);
        uint8_t k2 = two_frame ? (uint8_t)(iv2 >> 56) : 0;
        if ((uint8_t)(k1 ^ k2) != target[i]) return 0;
        rounds = 19;
    }
    return 1;
}

/*
 * Search keys in [start, start + count).
 * two_frame != 0 : target = ct1 XOR ct2 (frames share plaintext prefix)
 * two_frame == 0 : target = known keystream prefix (known plaintext)
 * Returns 1 and stores the key in *out_key when found, 0 otherwise.
 */
TEA1_EXPORT int tea1_native_search(uint32_t start, uint32_t count,
                                   uint32_t iv1, uint32_t iv2,
                                   const uint8_t *target, int nbytes, int two_frame,
                                   volatile uint32_t *progress, volatile int *stop,
                                   uint32_t *out_key)
{
    if (!g_tables_ready) tea1_native_init();
    uint64_t e1 = expand_iv(iv1);
    uint64_t e2 = expand_iv(iv2);
    for (uint32_t i = 0; i < count; i++) {
        if ((i & 0xFFFFu) == 0) {
            if (stop && *stop) { if (progress) *progress = i; return 0; }
            if (progress) *progress = i;
        }
        uint32_t key = start + i;
        if (match_key(key, e1, e2, target, nbytes, two_frame)) {
            if (out_key) *out_key = key;
            if (progress) *progress = i;
            if (stop) *stop = 1;
            return 1;
        }
    }
    if (progress) *progress = count;
    return 0;
}
