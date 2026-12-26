// Device trial for the single-player transition into The Reunion.
// The engine owns all entities. Only call its normal create/bind/show methods.
// Never write entity data, modify saves, or replace a player's weapon.
#pragma once
#include "modules.h"
#include <stdio.h>
#include <string.h>

// Offsets are relative to the relocated Linux depot 661 server image.
// Check its ELF build ID, vtables and translated targets before using this ABI.
enum {
    P2_LIST_PTR = 0x11b0d9c, P2_LIST = 0x12612e0,
    P2_PLAYER = 0xde3b10, P2_GUN = 0xde8b08, P2_VM = 0xd07358,
    P2_CREATE_VM = 0x997290, P2_BIND_VM = 0x4505a0, P2_SHOW_VM = 0x4510e0,
    P2_REF = 0x2e8, P2_ACTIVE = 0x874, P2_VIEW = 0xe1c,
    P2_DRAW = 0x8a8 + 0x88, P2_LIFE = 0x23d, P2_OBSERVER = 0xbfc,
    P2_CAMERA = 0xf18, P2_HOLDING = 0x168c,
    P2_OWNER = 0x4c8, P2_SLOT = 0x4cc, P2_PRIMARY = 0x4d0, P2_SECONDARY = 0x4d4,
    P2_VM_OWNER = 0x4e0, P2_VM_WEAPON = 0x4dc, P2_VM_SLOT = 0x4d4,
    P2_MODEL = 0xc2, P2_EFFECTS = 0xb0, P2_NODRAW = 0x20
};

typedef struct {
    uint32_t player, weapon;
    float primary, secondary;
    int sampled, attempted;
    uint64_t next;
} P2ViewTrial;

static int p2_trial_map(const char *level) {
    if (!strncmp(level, "maps/", 5)) level += 5;
    return !strcmp(level, "sp_a3_speed_ramp.bsp") || !strcmp(level, "sp_a3_speed_flings.bsp") ||
           !strcmp(level, "sp_a3_portal_intro.bsp") || !strcmp(level, "sp_a3_end.bsp") ||
           !strncmp(level, "sp_a4_", 6);
}

static uint32_t p2_server_base(void) {
    static const unsigned char id[20] = {
        0x37,0xb7,0x57,0x91,0x97,0x88,0x28,0xe1,0xf0,0x3f,
        0x27,0xe1,0x20,0x48,0xe4,0x82,0x69,0x68,0xd0,0x53
    };
    const GuestModule *mod = rt_find_module("server.so");
    if (!mod || !mod->base || mod->base > RT_IMPORT_BASE - 0x1400000) return 0;
    uint32_t b = mod->base;
    if (memcmp(GPTR(b + 0x184), id, sizeof(id)) ||
        R32(b + P2_LIST_PTR) != b + P2_LIST ||
        R32(b + P2_PLAYER + 0x568) != b + P2_CREATE_VM ||
        R32(b + P2_GUN + 0x400) != b + P2_BIND_VM ||
        R32(b + P2_GUN + 0x434) != b + P2_SHOW_VM ||
        !rt_lookup(b + P2_CREATE_VM) || !rt_lookup(b + P2_BIND_VM) || !rt_lookup(b + P2_SHOW_VM))
        return 0;
    return b;
}

static int p2_object(uint32_t obj, uint32_t bytes) {
    return obj >= 0x10000 && obj < RT_HANDLE_BASE - bytes && !(obj & 3) &&
           rt_guest_readable(obj) && rt_guest_readable(obj + bytes - 1);
}

// Check both parts of the server EHANDLE. An old entity index can be reused.
static uint32_t p2_entity(uint32_t b, uint32_t handle, uint32_t type, uint32_t size) {
    unsigned index = handle & 0xffff;
    if (!index || index >= 2048) return 0;
    uint32_t entry = b + P2_LIST + index * 24;
    if (R32(entry + 8) != (handle >> 16)) return 0;
    uint32_t obj = R32(entry + 4);
    if (!p2_object(obj, size) || R32(obj) != b + type || R32(obj + P2_REF) != handle) return 0;
    return obj;
}

// 0: null or expired, 1: a verified slot-zero viewmodel, -1: unexpected live object.
static int p2_view(uint32_t b, uint32_t player, uint32_t *view) {
    *view = 0;
    uint32_t handle = R32(player + P2_VIEW);
    if (handle == UINT32_MAX) return 0;
    unsigned index = handle & 0xffff;
    if (!index || index >= 2048) return -1;
    uint32_t entry = b + P2_LIST + index * 24;
    if ((handle >> 16) != R32(entry + 8) || !R32(entry + 4)) return 0;
    uint32_t v = p2_entity(b, handle, P2_VM, 0x4e4);
    if (!v || R32(v + P2_VM_OWNER) != R32(player + P2_REF) || R32(v + P2_VM_SLOT)) return -1;
    *view = v;
    return 1;
}

// Wait for two samples and a change of the active gun's attack cooldown.
// Do not force the model during cutscenes, in the menu or while carrying an object.
static void p2_poll_view(P2ViewTrial *trial, CPU *cpu, uint64_t now, const char *level,
                         int menu, int client_gun, int client_has_view) {
    if (menu || !p2_trial_map(level) || client_gun <= 0 || client_gun >= 2048) {
        trial->sampled = 0;
        return;
    }
    if (trial->attempted || now < trial->next) return;
    trial->next = now + 500;
    uint32_t b = p2_server_base();
    if (!b) {
        fprintf(stderr, "[ios] portalgun: unsupported server build, skipped\n");
        trial->attempted = 1;
        return;
    }
    uint32_t serial = R32(b + P2_LIST + 24 + 8);
    uint32_t player = p2_entity(b, (serial << 16) | 1, P2_PLAYER, P2_HOLDING + 1);
    if (!player || R8(player + P2_LIFE) || R32(player + P2_OBSERVER) ||
        (R32(player + P2_CAMERA) != UINT32_MAX && R32(player + P2_CAMERA) != R32(player + P2_REF)) ||
        R8(player + P2_HOLDING)) {
        trial->sampled = 0;
        return;
    }
    uint32_t active = R32(player + P2_ACTIVE);
    uint32_t gun = p2_entity(b, active, P2_GUN, P2_SECONDARY + 4);
    if (!gun || (active & 0xffff) != (unsigned)client_gun || R32(gun + P2_SLOT) ||
        R32(gun + P2_OWNER) != R32(player + P2_REF)) {
        trial->sampled = 0;
        return;
    }
    uint32_t view;
    int state = p2_view(b, player, &view);
    int model = view ? R16(view + P2_MODEL) : 0;
    int hidden = view && (R32(view + P2_EFFECTS) & P2_NODRAW);
    int bound = view && R32(view + P2_VM_WEAPON) == active;
    float primary = RF(gun + P2_PRIMARY), secondary = RF(gun + P2_SECONDARY);
    int same = trial->sampled && trial->weapon == active && trial->player == R32(player + P2_REF);
    int fired = same && (primary > trial->primary || secondary > trial->secondary);
    if (!same)
        fprintf(stderr, "[ios] portalgun: server_vm=%d client_vm=%d draw=%u model=%d bound=%d hidden=%d\n",
                state, client_has_view, (unsigned)R8(player + P2_DRAW), model, bound, hidden);
    trial->sampled = 1;
    trial->weapon = active;
    trial->player = R32(player + P2_REF);
    trial->primary = primary;
    trial->secondary = secondary;
    if (state == 1 && bound && model && !hidden && client_has_view) {
        trial->next = UINT64_MAX; // Healthy until next map or reload.
        return;
    }
    if (!fired || state < 0 || R8(player + P2_DRAW) != 1) return;
    if (!state && client_has_view) return; // conflicting observations, wait for a fresh sample
    trial->attempted = 1;
    if (!state) {
        uint32_t args[2] = {player, 0};
        rt_invoke(cpu, b + P2_CREATE_VM, args, 2);
        if (p2_view(b, player, &view) != 1) {
            fprintf(stderr, "[ios] portalgun: view creation not confirmed\n");
            return;
        }
    }
    if (R32(player + P2_ACTIVE) != active || p2_entity(b, active, P2_GUN, P2_SECONDARY + 4) != gun) return;
    rt_invoke(cpu, b + P2_BIND_VM, &gun, 1);
    if (p2_view(b, player, &view) != 1 || R32(view + P2_VM_WEAPON) != active) return;
    uint32_t args[2] = {gun, 1};
    rt_invoke(cpu, b + P2_SHOW_VM, args, 2);
    fprintf(stderr, "[ios] portalgun: requested %s after attack, model=%u hidden=%u\n",
            state ? "rebind" : "create and bind", (unsigned)R16(view + P2_MODEL),
            (unsigned)!!(R32(view + P2_EFFECTS) & P2_NODRAW));
}
