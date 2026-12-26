// État du jeu pour les commandes tactiles : interface du jeu (menus, pause,
// écrans de chargement) affichée ou non.
//
// Aucun appel SDL ne le dit sur iOS : le moteur ne capture jamais la souris et
// appelle SDL_ShowCursor(1) à chaque image, en partie comme au menu. On demande
// donc au moteur : IEngineVGui (« VEngineVGui001 », obtenu par CreateInterface
// d'engine.so), méthode IsGameUIVisible, 4e entrée de sa table virtuelle (deux
// destructeurs, GetPanel, IsGameUIVisible ; vérifié dans le code traduit :
// m_pGameUI ? m_pGameUI->IsGameUIActive() : false).
//
// Il règle aussi, pour la manette virtuelle du stick tactile (touch_controls.m),
// la courbe de réponse du déplacement au joystick (joy_response_move) : voir
// plus bas.
//
// Appelé depuis SDL_PollEvent (sdl_ios.m), sur le thread principal du jeu,
// verrou invité tenu, au plus dix fois par seconde.
#include <TargetConditionals.h>
#if TARGET_OS_IPHONE
#include <SDL.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "game_ios.h"
#include "modules.h"
#include "rt.h"
#include "portal2_viewmodel.h"

static uint32_t engine_vgui;      // objet IEngineVGui invité (0 : pas encore)
static uint32_t engine_client;    // VEngineClient015 : nom de la carte courante
static int ui_visible = 1;        // menus au démarrage
static uint64_t next_query, next_lookup, next_level_query;
static char last_level[128];

void rt_input_nudge_mouse(void);   // runtime/sdl_input.c
int rt_ios_game_ui_visible(void) { return ui_visible; }

// ---- Courbe de réponse du déplacement au joystick ------------------------
// La configuration Xbox du jeu (cfg/joy_configuration.cfg, config.cfg) règle
// joy_response_move à 5 : inclinaison réduite de moitié jusqu'à 60 %, entière
// au-delà, d'où un trou entre 30 et 60 % de la vitesse de marche. Mesuré dans
// le simulateur : vitesse = 175 × courbe((axe - 0,15) / 0,85), 0,15 étant
// joy_forwardthreshold/joy_sidethreshold. Pour le stick tactile, le jeu passe
// en réponse linéaire (0) tant que la manette virtuelle est là, et retrouve sa
// valeur quand elle part (vraie manette branchée).
//
// Variables lues et écrites par ICvar (libvstdlib.so ; « VEngineCvar007 »
// pour Portal 2, « VEngineCvar004 » pour HL2) : FindCommandBase, 14e entrée de
// sa table pour Portal 2 (IAppSystem en a 8, puis AllocateDLLIdentifier,
// Register/UnregisterConCommand, UnregisterConCommands, GetCommandLineValue ;
// même indice que l'outil SAR), 11e pour HL2 (game_ios.c). Le résultat
// est vérifié par son nom (ConCommandBase : vptr, m_pNext, m_bRegistered,
// m_pszName) avant tout usage ; la valeur est posée par IConVar::SetValue(const
// char *), 1re entrée de la table d'IConVar (à +24 dans ConVar), et relue dans
// m_pszString (+36) du parent (+28).
static uint32_t icvar;            // 0 : pas encore ; 1 : introuvable
static int linear_wanted;         // demandé par touch_controls.m
static char saved_response[16];   // valeur du jeu à rendre ("" : rien à rendre)
static int response = -1;         // valeur actuelle de joy_response_move (-1 : inconnue)
static int convar_broken;         // vérification échouée : ne plus rien tenter

void rt_ios_move_response_linear(int on) { linear_wanted = on; }
int rt_ios_move_response(void) { return response; }

static uint32_t guest_text(const char *text) {
    uint32_t address = rt_alloc((uint32_t)strlen(text) + 1);
    if (address) memcpy(GPTR(address), text, strlen(text) + 1);
    return address;
}
static int plausible(uint32_t address) { return address >= 0x10000 && address < RT_IMPORT_BASE - 64; }
// ConVar invitée de ce nom, ou 0.
static uint32_t find_convar(CPU *c, const char *name) {
    if (!icvar) {
        const GuestModule *vstdlib = rt_find_module("libvstdlib.so");
        uint32_t create = vstdlib ? rt_module_symbol(vstdlib, "CreateInterface") : 0;
        uint32_t text = create ? guest_text(rt_ios_current_game()->cvar_interface) : 0;
        uint32_t args[2] = {text, 0};
        icvar = text ? rt_invoke(c, create, args, 2) : 0;
        rt_free(text);
        if (!icvar) icvar = 1;
    }
    if (icvar == 1) return 0;
    uint32_t text = guest_text(name);
    if (!text) return 0;
    uint32_t args[2] = {icvar, text};
    uint32_t base = rt_invoke(c, R32(R32(icvar) + rt_ios_current_game()->find_command_base * 4), args, 2);
    rt_free(text);
    if (!plausible(base) || !plausible(R32(base + 12)) || strcmp(GPTR(R32(base + 12)), name) ||
        !plausible(R32(base + 28))) return 0;
    return base;
}
static const char *convar_string(uint32_t convar) {
    uint32_t text = R32(R32(convar + 28) + 36);
    return plausible(text) ? GPTR(text) : "";
}

// ---- Inventaire direct des entités client (lecture seule) -----------------
static uint32_t client_entity_list;
static int client_gun, client_has_view;
static P2ViewTrial trial;
static uint64_t next_entity_inventory_query, entity_inventory_retry_until;

static void poll_client_entity_inventory(CPU *c) {
    client_gun = client_has_view = 0;
    if (!client_entity_list) {
        const GuestModule *client = rt_find_module("client.so");
        uint32_t create = client ? rt_module_symbol(client, "CreateInterface") : 0;
        if (!client || !create) {
            fprintf(stderr, "[ios] entity inventory: client.so/CreateInterface unavailable\n");
            return;
        }
        uint32_t name = guest_text("VClientEntityList003");
        if (!name) return;
        uint32_t args[2] = {name, 0};
        client_entity_list = rt_invoke(c, create, args, 2);
        rt_free(name);
        if (!plausible(client_entity_list)) {
            client_entity_list = 0;
            fprintf(stderr, "[ios] entity inventory: VClientEntityList003 unavailable\n");
            return;
        }
        fprintf(stderr, "[ios] entity inventory: VClientEntityList003 ready\n");
    }

    uint32_t vtable = R32(client_entity_list);
    if (!plausible(vtable) || !plausible(R32(vtable + 20)) ||
        !plausible(R32(vtable + 24)) || !plausible(R32(vtable))) {
        fprintf(stderr, "[ios] entity inventory: invalid interface vtable\n");
        client_entity_list = 0;
        return;
    }
    // IClientEntityList: NumberOfEntities(bool) = slot 5,
    // GetHighestEntityIndex() = slot 6, GetClientNetworkable(int) = slot 0.
    uint32_t count_args[2] = {client_entity_list, 0};
    int32_t count = (int32_t)rt_invoke(c, R32(vtable + 20), count_args, 2);
    int32_t highest = (int32_t)rt_invoke(c, R32(vtable + 24), &client_entity_list, 1);
    if (count < 0 || count > 8192 || highest < -1 || highest > 8192) {
        fprintf(stderr, "[ios] entity inventory: invalid count=%d highest=%d\n", count, highest);
        return;
    }
    int matched = 0;
    for (int32_t index = 0; index <= highest; ++index) {
        uint32_t entity_args[2] = {client_entity_list, (uint32_t)index};
        uint32_t networkable = rt_invoke(c, R32(vtable), entity_args, 2);
        if (!plausible(networkable)) continue;
        uint32_t network_vtable = R32(networkable);
        if (!plausible(network_vtable) || !plausible(R32(network_vtable + 8))) continue;
        // IClientNetworkable::GetClientClass() = slot 2.
        uint32_t client_class = rt_invoke(c, R32(network_vtable + 8), &networkable, 1);
        if (!plausible(client_class)) continue;
        uint32_t class_name = R32(client_class + 8); // ClientClass::m_pNetworkName
        if (!plausible(class_name)) continue;
        uint32_t length = rt_string_length(c, class_name);
        if (!length || length >= 128) continue;
        char local_name[128];
        memcpy(local_name, GPTR(class_name), length);
        local_name[length] = 0;
        if (!strcmp(local_name, "CWeaponPortalgun")) {
            client_gun = client_gun ? -1 : index;
            ++matched;
        } else if (!strcmp(local_name, "CPredictedViewModel") || !strcmp(local_name, "CBaseViewModel")) {
            client_has_view = 1;
            ++matched;
        }
    }
    fprintf(stderr, "[ios] entity inventory: count=%d highest=%d matching=%d gun=%d view=%d\n",
            count, highest, matched, client_gun, client_has_view);
}

// L'interface peut exister avant que les entités du niveau soient enregistrées.
// Réessayer brièvement après le premier nom de carte, sans spammer chaque frame.
static void poll_entity_inventory_retry(CPU *c, uint64_t now) {
    if (!entity_inventory_retry_until || now > entity_inventory_retry_until) {
        entity_inventory_retry_until = 0;
        return;
    }
    if (now < next_entity_inventory_query) return;
    next_entity_inventory_query = now + 750;
    poll_client_entity_inventory(c);
}

// ---- Diagnostic viewmodel après chaque changement de carte ----------------
// Portal 2 Linux expose VEngineClient015::GetLevelName à l'entrée 52.
// Lecture seule : on journalise les variables qui peuvent masquer le modèle,
// sans modifier le rendu ni la configuration du joueur.
static void poll_level_diagnostics(CPU *c, uint64_t now) {
    if (now < next_level_query) return;
    next_level_query = now + 1000;
    if (!engine_client) {
        const GuestModule *engine = rt_find_module("engine.so");
        uint32_t create = engine ? rt_module_symbol(engine, "CreateInterface") : 0;
        uint32_t name = create ? guest_text("VEngineClient015") : 0;
        if (!name) return;
        uint32_t args[2] = {name, 0};
        engine_client = rt_invoke(c, create, args, 2);
        rt_free(name);
        if (!engine_client) return;
        fprintf(stderr, "[ios] viewmodel diagnostic: VEngineClient015 ready\n");
    }
    uint32_t method = R32(R32(engine_client) + 52 * 4); // GetLevelName, Portal 2 Linux ABI
    uint32_t level = rt_invoke(c, method, &engine_client, 1);
    if (!plausible(level)) { last_level[0] = 0; return; }
    uint32_t length = rt_string_length(c, level);
    if (!length || length >= sizeof(last_level)) { last_level[0] = 0; return; }
    char current[sizeof(last_level)];
    memcpy(current, GPTR(level), length);
    current[length] = 0;
    if (!strcmp(current, last_level)) {
        poll_entity_inventory_retry(c, now);
        return;
    }
    snprintf(last_level, sizeof(last_level), "%s", current);
    trial = (P2ViewTrial){0};
    client_gun = client_has_view = 0;
    entity_inventory_retry_until = now + 15000;
    next_entity_inventory_query = now;
    uint32_t draw = find_convar(c, "r_drawviewmodel");
    uint32_t fov = find_convar(c, "viewmodel_fov");
    fprintf(stderr, "[ios] level changed: %s | r_drawviewmodel=%s | viewmodel_fov=%s\n",
            current, draw ? convar_string(draw) : "<missing>",
            fov ? convar_string(fov) : "<missing>");
    poll_entity_inventory_retry(c, now);
}
static int set_convar(CPU *c, uint32_t convar, const char *value) {
    uint32_t text = guest_text(value);
    if (!text) return 0;
    uint32_t args[2] = {convar + 24, text};
    rt_invoke(c, R32(R32(convar + 24)), args, 2);
    rt_free(text);
    return !strcmp(convar_string(convar), value);
}
static void update_move_response(CPU *c) {
    if (convar_broken) return;
    uint32_t convar = find_convar(c, "joy_response_move");
    if (!convar) {
        if (icvar && !ui_visible) { convar_broken = 1; fprintf(stderr, "[ios] joy_response_move introuvable : réponse du jeu gardée\n"); }
        return;
    }
    const char *now = convar_string(convar);
    if (linear_wanted && strcmp(now, "0")) {
        // Pas pendant un menu : la configuration y est encore exécutée et
        // écraserait la valeur ; elle l'est avant l'entrée en partie.
        if (ui_visible) { response = now[0] ? (int)strtol(now, NULL, 10) : -1; return; }
        snprintf(saved_response, sizeof(saved_response), "%s", now);
        if (!set_convar(c, convar, "0")) {
            convar_broken = 1; saved_response[0] = 0;
            fprintf(stderr, "[ios] joy_response_move : écriture non vérifiée, réponse du jeu gardée\n");
        } else fprintf(stderr, "[ios] joy_response_move %s -> 0 (stick tactile linéaire)\n", saved_response);
    } else if (!linear_wanted && saved_response[0]) {
        if (!strcmp(now, "0")) set_convar(c, convar, saved_response);
        fprintf(stderr, "[ios] joy_response_move rendu : %s\n", convar_string(convar));
        saved_response[0] = 0;
    }
    now = convar_string(convar);
    response = now[0] ? (int)strtol(now, NULL, 10) : -1;
}

// ---- Commandes console (P2_IOS_AUTOEXEC, ci-dessous) ----------------------
// Trouvées par ICvar (FindCommandBase, comme les variables), puis leur rappel
// appelé directement avec un CCommand invité : ConCommand garde le rappel à
// +24 et ses drapeaux à +32 (bit 1 : rappel à arguments, bit 2 : interface) ;
// CCommand = argc, taille d'argv[0], deux tampons de 512 octets, 64 pointeurs.
// Diagnostics seulement (getpos ; P2_IOS_AUTOEXEC pour le banc). Une commande
// du serveur (setpos…) passe par « cmd », qui l'envoie comme un joueur.
static void run_console_command(CPU *c, const char *line) {
    enum { ARGV = 64, LENGTH = 512, SIZE = 8 + 2 * LENGTH + 4 * ARGV };
    char name[64] = {0};
    sscanf(line, "%63s", name);
    if (!name[0] || strlen(line) >= LENGTH) return;
    if (!icvar) find_convar(c, "joy_response_move");   // initialise icvar
    if (icvar <= 1) return;
    uint32_t text = guest_text(name);
    if (!text) return;
    uint32_t args[2] = {icvar, text};
    uint32_t base = rt_invoke(c, R32(R32(icvar) + rt_ios_current_game()->find_command_base * 4), args, 2);
    rt_free(text);
    if (!plausible(base) || !plausible(R32(base + 12)) || strcmp(GPTR(R32(base + 12)), name)) {
        fprintf(stderr, "[ios] commande %s introuvable\n", name); return;
    }
    uint32_t callback = R32(base + 24); uint8_t bits = *(uint8_t *)GPTR(base + 32);
    if (!plausible(callback) || (bits & 4)) { fprintf(stderr, "[ios] commande %s : rappel inattendu\n", name); return; }
    uint32_t command = rt_alloc(SIZE);
    if (!command) return;
    memset(GPTR(command), 0, SIZE);
    char *full = GPTR(command + 8), *argv = GPTR(command + 8 + LENGTH);
    snprintf(full, LENGTH, "%s", line);
    // Mots séparés par des espaces, chacun terminé par un zéro dans m_pArgvBuffer.
    uint32_t argc = 0, at = 0;
    for (const char *p = line; *p && argc < ARGV;) {
        while (*p == ' ') ++p;
        if (!*p) break;
        W32(command + 8 + 2 * LENGTH + 4 * argc, command + 8 + LENGTH + at);
        while (*p && *p != ' ' && at < LENGTH - 1) argv[at++] = *p++;
        argv[at++] = 0; ++argc;
    }
    W32(command, argc); W32(command + 4, (uint32_t)strlen(name));
    fprintf(stderr, "[ios] commande %s\n", line);
    if (bits & 2) rt_invoke(c, callback, &command, 1); else rt_invoke(c, callback, NULL, 0);
    rt_free(command);
}
// P2_IOS_AUTOEXEC="var=valeur;commande args;pause 2;…" : exécuté 5 s après la
// première entrée en partie (banc : sv_cheats=1;cmd setpos …;cmd setang …) ;
// « pause N » attend N secondes avant la suite.
static void autoexec(CPU *c) {
    static int done; static uint64_t resume; static char plan[1024]; static char *next, *save;
    if (done || ui_visible) return;
    uint64_t now = SDL_GetTicks64();
    if (!next) {
        const char *e = getenv("P2_IOS_AUTOEXEC");
        if (!e || !*e) { done = 1; return; }
        snprintf(plan, sizeof(plan), "%s", e);
        next = strtok_r(plan, ";", &save);
        resume = now + 5000;
    }
    while (next && now >= resume) {
        char *item = next; next = strtok_r(NULL, ";", &save);
        while (*item == ' ') ++item;
        char *equal = strchr(item, '=');
        double seconds;
        if (sscanf(item, "pause %lf", &seconds) == 1) resume = now + (uint64_t)(seconds * 1000);
        else if (equal && !strchr(item, ' ')) {
            *equal = 0;
            uint32_t convar = find_convar(c, item);
            int ok = convar && set_convar(c, convar, equal + 1);
            fprintf(stderr, "[ios] %s = %s : %s\n", item, equal + 1, ok ? "posé" : "échec");
        } else run_console_command(c, item);
    }
    if (!next) done = 1;
}

void rt_ios_game_state_poll(void) {
    uint64_t now = SDL_GetTicks64();
    if (now < next_query) return;
    next_query = now + 100;
    CPU *c = rt_foreign_thread_attach();   // thread invité courant : son CPU
    if (!c) return;
    if (!strcmp(rt_ios_current_game()->name, "portal2")) poll_level_diagnostics(c, now);
    if (!engine_vgui) {
        if (now < next_lookup) return;
        next_lookup = now + 1000;   // engine.so pas encore initialisé : réessayer
        const GuestModule *engine = rt_find_module("engine.so");
        uint32_t create = engine ? rt_module_symbol(engine, "CreateInterface") : 0;
        static uint32_t name;
        if (!name && (name = rt_alloc(sizeof("VEngineVGui001")))) memcpy(GPTR(name), "VEngineVGui001", sizeof("VEngineVGui001"));
        if (!create || !name) return;
        uint32_t args[2] = {name, 0};
        engine_vgui = rt_invoke(c, create, args, 2);
        if (engine_vgui) fprintf(stderr, "[ios] état du jeu : IEngineVGui à %#x\n", engine_vgui);
        if (!engine_vgui) return;
    }
    uint32_t method = R32(R32(engine_vgui) + 3 * 4);
    int visible = (rt_invoke(c, method, &engine_vgui, 1) & 0xff) != 0;
    if (visible != ui_visible) fprintf(stderr, "[ios] interface du jeu %s\n", visible ? "affichée" : "masquée");
    // En jeu, les commandes tactiles sont une manette : Source ouvre alors ses
    // menus en mode manette, curseur caché et souris ignorée. Un vrai
    // déplacement de souris le ramène en mode souris (runtime/sdl_input.c).
    if (visible && !ui_visible) rt_input_nudge_mouse();
    if (!visible && ui_visible && p2_trial_map(last_level)) {
        // Also resample after reloading a save on the same map.
        trial = (P2ViewTrial){.next = now + 1500};
        client_gun = client_has_view = 0;
        next_entity_inventory_query = now;
        entity_inventory_retry_until = now + 15000;
    }
    ui_visible = visible;
    if (p2_trial_map(last_level)) {
        int attempted = trial.attempted;
        p2_poll_view(&trial, c, now, last_level, visible, client_gun, client_has_view);
        if (!attempted && trial.attempted) {
            next_entity_inventory_query = now + 500;
            entity_inventory_retry_until = now + 4000;
        }
    }
    if (linear_wanted || saved_response[0]) update_move_response(c);
    autoexec(c);
}
#endif
