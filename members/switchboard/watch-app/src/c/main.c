// Talk, read what it heard, approve. Nothing runs on the Mac until you press Select on the transcript,
// except in fast mode: it stops when you go quiet and sends without asking. Settings, in the list, picks
// the mode for each way of opening the app; out of the box only quick launch with Down is fast.
#include <pebble.h>

typedef enum { STARTING, ANSWER, LISTENING, HEARING, REVIEW, SENDING, DONE, EMPTY, PICKING } State;

#define TITLE_H 30
#define HINT_H 22
#define SCROLL_STEP 60

static Window *s_window;
static ActionBarLayer *s_bar;
static Layer *s_title_bg;
static TextLayer *s_title, *s_hint;
static ScrollLayer *s_scroll;
static TextLayer *s_text;
static GBitmap *s_up, *s_down, *s_stop, *s_send, *s_list, *s_mic;
static GColor s_title_color;
static State s_state = STARTING;
static char s_buf[8200];
static char s_heading[72];
static char s_who[64];  // who the next message goes to; empty lets it be decided
static bool s_fast;

// The list behind a held Select. Fixed rows come first; picks are numbered 0 Automatic, 1 Operator, 2 New chat, 3+ sessions.
#define MAX_SESSIONS 24
#define FIXED_PICKS 3
static Window *s_list_window;
static MenuLayer *s_menu;
static State s_list_from;
static bool s_list_picked;
static int s_session_count;
static char s_names[MAX_SESSIONS][40];
static char s_infos[MAX_SESSIONS][32];
static const char *const FIXED[FIXED_PICKS] = {"Automatic", "Operator", "New chat"};
static const char *const FIXED_INFO[FIXED_PICKS] = {"Let it decide", "Answers or passes it on", "A fresh session"};
#define SETTINGS_ROW FIXED_PICKS  // right after the fixed rows, so it doesn't move as sessions load

// Fast or ask, for each way of opening the app: 0 the app menu, then quick launch with each button.
#define LAUNCHES 5
#define PERSIST_FAST 1  // keys 1..5, one per launch
static const char *const LAUNCH_NAME[LAUNCHES] = {"App menu", "Up button", "Select button", "Down button", "Back button"};
static const int LAUNCH_SLOT[LAUNCHES] = {0, 1 + BUTTON_ID_UP, 1 + BUTTON_ID_SELECT, 1 + BUTTON_ID_DOWN, 1 + BUTTON_ID_BACK};
static Window *s_settings_window;
static MenuLayer *s_settings_menu;

static int launch_slot(void) { return launch_reason() == APP_LAUNCH_QUICK_LAUNCH ? 1 + launch_button() : 0; }

static bool fast_for(int slot) {
  return persist_exists(PERSIST_FAST + slot) ? persist_read_bool(PERSIST_FAST + slot) : slot == 1 + BUTTON_ID_DOWN;
}

// You can use the whole app without looking: each step has its own buzz.
static void buzz(const uint32_t *durations, uint32_t count) {
  vibes_cancel();
  vibes_enqueue_custom_pattern((VibePattern){.durations = durations, .num_segments = count});
}
static const uint32_t BUZZ_LISTENING[] = {120};
static const uint32_t BUZZ_READY[] = {120, 120, 120};
static const uint32_t BUZZ_SENT[] = {500};
static const uint32_t BUZZ_ANSWER[] = {450, 150, 120};
static const uint32_t BUZZ_FAILED[] = {80, 80, 80, 80, 80};
#define BUZZ(pattern) buzz(pattern, ARRAY_LENGTH(pattern))

// So you can read it without tapping, which would also tap whatever just appeared. Off after a while, for the battery.
#define LIGHT_MS 30000
static AppTimer *s_light_timer;

static void light_off(void *context) {
  s_light_timer = NULL;
  light_enable(false);
}

static void wake(void) {
  light_enable(true);
  if (s_light_timer) {
    app_timer_reschedule(s_light_timer, LIGHT_MS);
  } else {
    s_light_timer = app_timer_register(LIGHT_MS, light_off, NULL);
  }
}

// How far along transcribing should be, from the recording's length. Holds short of the end: it's an estimate.
static Layer *s_bar_layer;
static AppTimer *s_tick;
static uint64_t s_estimate_from;
static int s_estimate_ms;
static char s_eta[32];

static uint64_t now_ms(void) {
  time_t seconds;
  uint16_t ms;
  time_ms(&seconds, &ms);
  return (uint64_t)seconds * 1000 + ms;
}

static int elapsed_ms(void) { return (int)(now_ms() - s_estimate_from); }

static void paint_progress(Layer *layer, GContext *ctx) {
  GRect all = layer_get_bounds(layer);
  int elapsed = elapsed_ms();
  int filled = elapsed >= s_estimate_ms ? all.size.w * 95 / 100 : all.size.w * 95 / 100 * elapsed / s_estimate_ms;
  graphics_context_set_stroke_color(ctx, GColorBlack);
  graphics_draw_round_rect(ctx, all, 4);
  graphics_context_set_fill_color(ctx, GColorBlue);
  graphics_fill_rect(ctx, GRect(0, 0, filled, all.size.h), 4, GCornersAll);
}

// --- drawing ------------------------------------------------------------------------------------

static void icon(ButtonId button, GBitmap *bitmap) {
  if (bitmap) {
    action_bar_layer_set_icon_animated(s_bar, button, bitmap, false);
  } else {
    action_bar_layer_clear_icon(s_bar, button);
  }
}

static void layout(void) {
  Layer *root = window_get_root_layer(s_window);
  GRect area = layer_get_unobstructed_bounds(root);
  int width = area.size.w - ACTION_BAR_WIDTH;
  bool hinted = text_layer_get_text(s_hint) && text_layer_get_text(s_hint)[0];
  int bottom = area.size.h - (hinted ? HINT_H : 0);
  layer_set_frame(s_title_bg, GRect(0, 0, width, TITLE_H));
  layer_set_frame(text_layer_get_layer(s_title), GRect(6, 0, width - 10, TITLE_H));
  layer_set_frame(text_layer_get_layer(s_hint), GRect(6, bottom, width - 10, HINT_H));
  GRect body = GRect(0, TITLE_H, width, bottom - TITLE_H);
  layer_set_frame(scroll_layer_get_layer(s_scroll), body);
  layer_set_frame(text_layer_get_layer(s_text), GRect(6, 4, width - 12, 16000));  // measure at full height, or long text is cut off
  GSize size = text_layer_get_content_size(s_text);
  layer_set_frame(text_layer_get_layer(s_text), GRect(6, 4, width - 12, size.h + 8));
  scroll_layer_set_content_size(s_scroll, GSize(width, size.h + 16));
  bool long_text = size.h + 16 > body.size.h;
  bool reading = s_state == ANSWER || s_state == REVIEW;
  bool can_list = s_state == LISTENING || s_state == EMPTY || s_state == DONE;
  icon(BUTTON_ID_UP, reading && long_text ? s_up : NULL);
  icon(BUTTON_ID_DOWN, reading && long_text ? s_down : can_list ? s_list : NULL);
  icon(BUTTON_ID_SELECT, s_state == ANSWER || s_state == EMPTY ? s_mic : s_state == REVIEW ? s_send : s_state == LISTENING ? s_stop : NULL);
}

static void paint_title(Layer *layer, GContext *ctx) {
  graphics_context_set_fill_color(ctx, s_title_color);
  graphics_fill_rect(ctx, layer_get_bounds(layer), 0, GCornerNone);
}

static void show(GColor color, const char *title, const char *body, const char *hint) {
  wake();
  layer_set_hidden(s_bar_layer, true);
  s_estimate_ms = 0;
  s_title_color = color;
  layer_mark_dirty(s_title_bg);
  strncpy(s_heading, title, sizeof(s_heading) - 1);
  text_layer_set_text(s_title, s_heading);
  if (body != s_buf) strncpy(s_buf, body, sizeof(s_buf) - 1);
  text_layer_set_text(s_text, s_buf);
  text_layer_set_text(s_hint, hint);
  layout();
  scroll_layer_set_content_offset(s_scroll, GPointZero, false);
}

static void area_changed(AnimationProgress progress, void *context) { layout(); }

#define NEUTRAL GColorBlack
#define HOT GColorRed
#define YOURS GColorBlue
#define THEIRS GColorIslamicGreen
#define BAD GColorOrange

static void tick(void *context) {
  s_tick = NULL;
  if (s_state != HEARING || !s_estimate_ms) return;
  int left = (s_estimate_ms - elapsed_ms() + 999) / 1000;
  if (left > 0) {
    snprintf(s_eta, sizeof(s_eta), "About %ds", left);
  } else {
    snprintf(s_eta, sizeof(s_eta), "Almost there...");
  }
  text_layer_set_text(s_text, s_eta);
  layer_mark_dirty(s_bar_layer);
  s_tick = app_timer_register(200, tick, NULL);
}

static void start_estimate(int ms) {
  if (s_state != HEARING) return;
  s_estimate_ms = ms > 0 ? ms : 1;
  s_estimate_from = now_ms();
  GRect area = layer_get_unobstructed_bounds(window_get_root_layer(s_window));
  layer_set_frame(s_bar_layer, GRect(8, TITLE_H + 44, area.size.w - ACTION_BAR_WIDTH - 16, 16));
  layer_set_hidden(s_bar_layer, false);
  if (!s_tick) tick(NULL);
}

// Fast mode: once you've gone quiet, count down to sending, so you can see it and skip it.
static AppTimer *s_countdown;
static uint64_t s_send_at;
static char s_count_text[80];

static void count(void *context) {
  s_countdown = NULL;
  if (s_state != LISTENING) return;
  int left = (int)(s_send_at - now_ms() + 999) / 1000;
  snprintf(s_count_text, sizeof(s_count_text), "Quiet. Sending in %ds\n\nSelect: send now", left > 0 ? left : 0);
  text_layer_set_text(s_text, s_count_text);
  s_countdown = app_timer_register(200, count, NULL);
}

static void quiet(int left_ms) {
  if (s_countdown) app_timer_cancel(s_countdown);
  s_countdown = NULL;
  if (s_state != LISTENING) return;
  if (left_ms > 0) {
    s_send_at = now_ms() + left_ms;
    count(NULL);
  } else {
    text_layer_set_text(s_text, s_buf);  // talking again: back to the listening text
  }
}

// --- the mic ------------------------------------------------------------------------------------

static void stopped(MicStreamStopReason reason, void *context) {
  if (s_state != LISTENING && s_state != STARTING) return;
  if (reason == MicStreamStopReasonPhone && s_state == STARTING) {
    s_state = DONE;
    show(BAD, "Mic refused", "Allow the microphone on this app's page in the Pebble app.", "");
    BUZZ(BUZZ_FAILED);
    return;
  }
  // A notification or the system took the mic: what you said so far still gets transcribed.
  s_state = HEARING;
  show(NEUTRAL, "Transcribing", "One moment...", "");
}

static void started(void *context) {
  s_state = LISTENING;
  static char title[72];
  snprintf(title, sizeof(title), "%s%s", s_who[0] ? "To: " : "Listening", s_who);
  show(HOT, title, s_fast ? "Say it. It sends after 5 seconds of quiet.\n\nSelect: send now" : "Say it, then press Select.\n\nDown: choose where it goes.", "");
  BUZZ(BUZZ_LISTENING);
}

static void listen(void) {
  s_state = STARTING;
  show(NEUTRAL, "Starting", "", "");
  MicStreamStartResult result = mic_stream_to_phone_start((MicStreamHandlers){.started = started, .stopped = stopped}, NULL);
  if (result != MicStreamStartOk) {
    s_state = DONE;
    static char why[48];
    snprintf(why, sizeof(why), "Couldn't start it (%d).", (int)result);
    show(BAD, "Mic trouble", why, "");
    BUZZ(BUZZ_FAILED);
  }
}

static void tell(uint32_t key, int32_t value, bool approve) {
  DictionaryIterator *out;
  if (app_message_outbox_begin(&out) == APP_MSG_OK) {
    dict_write_int32(out, key, value);
    if (approve) dict_write_uint8(out, MESSAGE_KEY_Approve, 1);
    app_message_outbox_send();
  }
}

// --- the list ---------------------------------------------------------------------------------

static int redo_rows(void) { return s_list_from == REVIEW ? 1 : 0; }

static uint16_t rows(MenuLayer *menu, uint16_t section, void *context) {
  return redo_rows() + FIXED_PICKS + 1 + s_session_count;
}

static void draw_row(GContext *ctx, const Layer *cell, MenuIndex *index, void *context) {
  int row = index->row - redo_rows();
  if (row < 0) {
    menu_cell_basic_draw(ctx, cell, "Redo", "Say it again", NULL);
  } else if (row < FIXED_PICKS) {
    menu_cell_basic_draw(ctx, cell, FIXED[row], FIXED_INFO[row], NULL);
  } else if (row == SETTINGS_ROW) {
    menu_cell_basic_draw(ctx, cell, "Settings", "Fast or ask, per button", NULL);
  } else {
    menu_cell_basic_draw(ctx, cell, s_names[row - FIXED_PICKS - 1], s_infos[row - FIXED_PICKS - 1], NULL);
  }
}

static void moved(MenuLayer *menu, MenuIndex now, MenuIndex before, void *context) { wake(); }

// --- settings: on top of the list, so Back returns to it ----------------------------------------

static uint16_t settings_rows(MenuLayer *menu, uint16_t section, void *context) { return LAUNCHES; }

static int16_t settings_header_h(MenuLayer *menu, uint16_t section, void *context) { return MENU_CELL_BASIC_HEADER_HEIGHT; }

static void settings_header(GContext *ctx, const Layer *cell, uint16_t section, void *context) {
  menu_cell_basic_header_draw(ctx, cell, "Opened with (next time)");
}

static void settings_draw(GContext *ctx, const Layer *cell, MenuIndex *index, void *context) {
  bool fast = fast_for(LAUNCH_SLOT[index->row]);
  menu_cell_basic_draw(ctx, cell, LAUNCH_NAME[index->row], fast ? "Fast: sends itself" : "Ask: review first", NULL);
}

static void settings_toggle(MenuLayer *menu, MenuIndex *index, void *context) {
  int slot = LAUNCH_SLOT[index->row];
  persist_write_bool(PERSIST_FAST + slot, !fast_for(slot));
  menu_layer_reload_data(menu);
  wake();
}

static void settings_load(Window *window) {
  Layer *root = window_get_root_layer(window);
  s_settings_menu = menu_layer_create(layer_get_bounds(root));
  menu_layer_set_normal_colors(s_settings_menu, GColorWhite, GColorBlack);
  menu_layer_set_highlight_colors(s_settings_menu, YOURS, GColorWhite);
  menu_layer_set_callbacks(s_settings_menu, NULL, (MenuLayerCallbacks){
    .get_num_rows = settings_rows, .get_header_height = settings_header_h, .draw_header = settings_header,
    .draw_row = settings_draw, .select_click = settings_toggle, .selection_changed = moved});
  menu_layer_set_click_config_onto_window(s_settings_menu, window);
  layer_add_child(root, menu_layer_get_layer(s_settings_menu));
}

static void settings_unload(Window *window) {
  menu_layer_destroy(s_settings_menu);
  s_settings_menu = NULL;
  window_destroy(window);
  s_settings_window = NULL;
}

static void open_settings(void) {
  if (s_settings_window) return;
  s_settings_window = window_create();
  window_set_window_handlers(s_settings_window, (WindowHandlers){.load = settings_load, .unload = settings_unload});
  window_stack_push(s_settings_window, true);
}

static void pick(MenuLayer *menu, MenuIndex *index, void *context) {
  int row = index->row - redo_rows();
  if (row == SETTINGS_ROW) {
    open_settings();
    return;
  }
  if (row > SETTINGS_ROW) row--;  // the phone numbers picks without the settings row
  s_list_picked = true;
  if (row < 0) {  // Redo: same destination, new words
    window_stack_remove(s_list_window, false);
    listen();
    return;
  }
  bool send_now = s_list_from == REVIEW;
  tell(MESSAGE_KEY_Pick, row, send_now);
  if (row == 0) {
    s_who[0] = 0;
  } else {
    strncpy(s_who, row < FIXED_PICKS ? FIXED[row] : s_names[row - FIXED_PICKS], sizeof(s_who) - 1);
  }
  window_stack_remove(s_list_window, false);
  if (send_now) {
    s_state = SENDING;
    show(NEUTRAL, "Sending", "", "");
  } else if (row >= FIXED_PICKS) {  // see what's going on first; the phone script fetches it
    s_state = HEARING;
    show(NEUTRAL, "Loading", s_who, "");
  } else {
    listen();
  }
}

static void list_load(Window *window) {
  Layer *root = window_get_root_layer(window);
  s_menu = menu_layer_create(layer_get_bounds(root));
  menu_layer_set_normal_colors(s_menu, GColorWhite, GColorBlack);
  menu_layer_set_highlight_colors(s_menu, YOURS, GColorWhite);
  menu_layer_set_callbacks(s_menu, NULL, (MenuLayerCallbacks){.get_num_rows = rows, .draw_row = draw_row, .select_click = pick, .selection_changed = moved});
  menu_layer_set_click_config_onto_window(s_menu, window);
  layer_add_child(root, menu_layer_get_layer(s_menu));
}

static void list_unload(Window *window) {
  menu_layer_destroy(s_menu);
  s_menu = NULL;
  window_destroy(window);
  s_list_window = NULL;
  if (s_list_picked) return;
  // Backed out. A stopped recording is gone, so offer to start again; anything else is still on screen.
  if (s_list_from == LISTENING || s_list_from == STARTING || s_list_from == DONE || s_list_from == EMPTY) {
    s_state = EMPTY;
    show(NEUTRAL, "Ready", "Press Select to talk.", "");
  } else {
    s_state = s_list_from;
    layout();
  }
}

static void open_list(void) {
  if (s_state == HEARING || s_state == SENDING || s_list_window) return;
  s_list_from = s_state;
  s_list_picked = false;
  s_session_count = 0;
  s_state = PICKING;  // set first, so the transcript of a stopped recording is ignored
  if (mic_stream_to_phone_is_active()) mic_stream_to_phone_stop();
  s_list_window = window_create();
  window_set_window_handlers(s_list_window, (WindowHandlers){.load = list_load, .unload = list_unload});
  window_stack_push(s_list_window, true);
  tell(MESSAGE_KEY_ListSessions, 1, false);
}

// --- buttons ------------------------------------------------------------------------------------

static void stop_listening(void) {
  quiet(0);
  s_state = HEARING;
  show(NEUTRAL, "Transcribing", "One moment...", "");
  mic_stream_to_phone_stop();  // the phone script gets audiostreamstop and uploads
  if (s_fast) BUZZ(BUZZ_READY);  // done listening; no review comes, so this is your cue
}

static void select_click(ClickRecognizerRef recognizer, void *context) {
  if (s_state == LISTENING) {
    stop_listening();
  } else if (s_state == REVIEW) {
    s_state = SENDING;
    show(NEUTRAL, "Sending", "", "");
    tell(MESSAGE_KEY_Approve, 1, false);
  } else if (s_state == EMPTY || s_state == ANSWER) {
    listen();
  }
}

// Only where Down is busy scrolling; everywhere else Down opens the list.
static void select_long(ClickRecognizerRef recognizer, void *context) {
  if (s_state == ANSWER || s_state == REVIEW) open_list();
}

static void scroll_by(int delta) {
  GPoint at = scroll_layer_get_content_offset(s_scroll);
  scroll_layer_set_content_offset(s_scroll, GPoint(at.x, at.y + delta), true);
  wake();
}

static void up_click(ClickRecognizerRef recognizer, void *context) { scroll_by(SCROLL_STEP); }

static void down_click(ClickRecognizerRef recognizer, void *context) {
  if (s_state == ANSWER || s_state == REVIEW) {
    scroll_by(-SCROLL_STEP);
  } else if (s_state == LISTENING || s_state == EMPTY || s_state == DONE) {
    open_list();
  }
}

static void clicks(void *context) {
  window_single_click_subscribe(BUTTON_ID_SELECT, select_click);
  window_long_click_subscribe(BUTTON_ID_SELECT, 500, select_long, NULL);
  window_single_repeating_click_subscribe(BUTTON_ID_UP, 150, up_click);
  window_single_repeating_click_subscribe(BUTTON_ID_DOWN, 150, down_click);
}

// --- messages from the phone script -------------------------------------------------------------

static void inbox(DictionaryIterator *in, void *context) {
  Tuple *t;
  if ((t = dict_find(in, MESSAGE_KEY_SessionCount))) {
    int index = dict_find(in, MESSAGE_KEY_SessionIndex)->value->int32;
    int count = t->value->int32;
    if (index >= 0 && index < MAX_SESSIONS) {
      strncpy(s_names[index], dict_find(in, MESSAGE_KEY_SessionName)->value->cstring, sizeof(s_names[0]) - 1);
      strncpy(s_infos[index], dict_find(in, MESSAGE_KEY_SessionInfo)->value->cstring, sizeof(s_infos[0]) - 1);
      s_session_count = index + 1 < count ? index + 1 : count;
    }
    if (s_menu) menu_layer_reload_data(s_menu);
    return;
  }
  if ((t = dict_find(in, MESSAGE_KEY_Estimate))) {
    start_estimate(t->value->int32);
    return;
  }
  if ((t = dict_find(in, MESSAGE_KEY_Quiet))) {
    quiet(t->value->int32);
    return;
  }
  if (dict_find(in, MESSAGE_KEY_StopNow)) {
    if (s_state == LISTENING) stop_listening();
    return;
  }
  if (s_fast && s_state == STARTING && (dict_find(in, MESSAGE_KEY_Ready) || dict_find(in, MESSAGE_KEY_Answer))) {
    tell(MESSAGE_KEY_Fast, 1, false);  // skip the unread answer: it already came as a notification
    listen();
  } else if (dict_find(in, MESSAGE_KEY_Ready)) {
    if (s_state == STARTING) listen();
  } else if ((t = dict_find(in, MESSAGE_KEY_Answer))) {
    Tuple *from = dict_find(in, MESSAGE_KEY_From);
    strncpy(s_who, from ? from->value->cstring : "", sizeof(s_who) - 1);
    if (s_state == DONE) BUZZ(BUZZ_ANSWER);  // it arrived while you waited; opening the app needs no buzz
    s_state = ANSWER;
    show(THEIRS, s_who, t->value->cstring, "Hold: other chats");
  } else if ((t = dict_find(in, MESSAGE_KEY_Status))) {
    s_state = DONE;
    if (dict_find(in, MESSAGE_KEY_Failed)) {
      show(BAD, "Not sent", t->value->cstring, "");
      BUZZ(BUZZ_FAILED);
    } else {
      Tuple *heard = dict_find(in, MESSAGE_KEY_Transcript);
      snprintf(s_buf, sizeof(s_buf), "%s%sWaiting for the answer...", heard ? heard->value->cstring : "", heard ? "\n\n" : "");
      show(NEUTRAL, t->value->cstring, s_buf, "Back: notify me instead");
      BUZZ(BUZZ_SENT);
    }
  } else if ((t = dict_find(in, MESSAGE_KEY_Transcript))) {
    if (s_state != HEARING) return;  // you moved on while it was transcribing
    if (t->value->cstring[0]) {
      s_state = REVIEW;
      show(YOURS, "Send this?", t->value->cstring, "Hold: where, redo");
      BUZZ(BUZZ_READY);
    } else {
      s_state = EMPTY;
      show(BAD, "Didn't catch that", "Press Select to try again.", "");
      BUZZ(BUZZ_FAILED);
    }
  }
}

// --- the window ---------------------------------------------------------------------------------

static TextLayer *label(GColor color, const char *font) {
  TextLayer *layer = text_layer_create(GRectZero);
  text_layer_set_background_color(layer, GColorClear);
  text_layer_set_text_color(layer, color);
  text_layer_set_font(layer, fonts_get_system_font(font));
  return layer;
}

static void load(Window *window) {
  Layer *root = window_get_root_layer(window);
  s_scroll = scroll_layer_create(GRectZero);
  scroll_layer_set_shadow_hidden(s_scroll, true);
  s_text = label(GColorBlack, FONT_KEY_GOTHIC_24_BOLD);
  text_layer_set_overflow_mode(s_text, GTextOverflowModeWordWrap);
  scroll_layer_add_child(s_scroll, text_layer_get_layer(s_text));
  layer_add_child(root, scroll_layer_get_layer(s_scroll));
  s_title_bg = layer_create(GRectZero);
  layer_set_update_proc(s_title_bg, paint_title);
  layer_add_child(root, s_title_bg);
  s_title = label(GColorWhite, FONT_KEY_GOTHIC_24_BOLD);
  text_layer_set_overflow_mode(s_title, GTextOverflowModeTrailingEllipsis);
  layer_add_child(root, text_layer_get_layer(s_title));
  s_hint = label(GColorBlack, FONT_KEY_GOTHIC_18_BOLD);
  layer_add_child(root, text_layer_get_layer(s_hint));
  s_bar_layer = layer_create(GRectZero);
  layer_set_update_proc(s_bar_layer, paint_progress);
  layer_set_hidden(s_bar_layer, true);
  layer_add_child(root, s_bar_layer);
  s_bar = action_bar_layer_create();
  action_bar_layer_set_background_color(s_bar, GColorBlack);
  action_bar_layer_set_click_config_provider(s_bar, clicks);
  action_bar_layer_add_to_window(s_bar, window);
  unobstructed_area_service_subscribe((UnobstructedAreaHandlers){.change = area_changed}, NULL);
  show(NEUTRAL, "Starting", "", "");
}

static void unload(Window *window) {
  if (mic_stream_to_phone_is_active()) mic_stream_to_phone_stop();
  light_enable(false);
  unobstructed_area_service_unsubscribe();
  if (s_tick) app_timer_cancel(s_tick);
  if (s_countdown) app_timer_cancel(s_countdown);
  layer_destroy(s_bar_layer);
  action_bar_layer_destroy(s_bar);
  text_layer_destroy(s_hint);
  text_layer_destroy(s_title);
  layer_destroy(s_title_bg);
  text_layer_destroy(s_text);
  scroll_layer_destroy(s_scroll);
}

int main(void) {
  s_fast = fast_for(launch_slot());
  s_up = gbitmap_create_with_resource(RESOURCE_ID_ICON_UP);
  s_down = gbitmap_create_with_resource(RESOURCE_ID_ICON_DOWN);
  s_stop = gbitmap_create_with_resource(RESOURCE_ID_ICON_STOP);
  s_send = gbitmap_create_with_resource(RESOURCE_ID_ICON_SEND);
  s_list = gbitmap_create_with_resource(RESOURCE_ID_ICON_LIST);
  s_mic = gbitmap_create_with_resource(RESOURCE_ID_ICON_MIC);
  s_window = window_create();
  window_set_window_handlers(s_window, (WindowHandlers){.load = load, .unload = unload});
  app_touch_navigation_enable(true);  // swipe to scroll, as well as the buttons
  app_message_register_inbox_received(inbox);
  app_message_open(8192, 64);
  window_stack_push(s_window, true);
  app_event_loop();
  window_destroy(s_window);
  gbitmap_destroy(s_up);
  gbitmap_destroy(s_down);
  gbitmap_destroy(s_stop);
  gbitmap_destroy(s_send);
  gbitmap_destroy(s_list);
  gbitmap_destroy(s_mic);
}
