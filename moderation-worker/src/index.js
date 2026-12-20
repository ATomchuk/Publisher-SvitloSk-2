// SvitloSk comment moderator (Cloudflare Worker).
//
// Keeps the discussion group clean and keeps Telegram's "Comment" button
// only under GPV schedule posts: mirrored channel posts in the group are
// deleted unless they are GPV posts (today/tomorrow), and comments are
// deleted unless they reply directly to a GPV post. GPV posts are
// recognized by message id from the publisher state branch and by caption
// prefix as a fallback (state may lag behind a just-published post).
//
// Required bindings/secrets:
//   TELEGRAM_BOT_TOKEN       (secret) moderator bot token
//   WEBHOOK_SECRET           (secret, required) value checked against Telegram header
//   DISCUSSION_GROUP_ID      (var)    discussion group chat id, e.g. -100...
//   TELEGRAM_CHANNEL_ID      (var)    channel chat id, e.g. -100... (optional)
//   STATE_URL                (var, optional) publisher state.json URL

const DEFAULT_STATE_URL =
  "https://raw.githubusercontent.com/ATomchuk/Publisher-SvitloSk-2/state/state.json";
// Must match the publisher's GPV captions exactly (photo_materials.py):
// today "Графік погодинних відключень на ...", tomorrow
// "Прогноз погодинних відключень на ...".
const GPV_CAPTION_PREFIXES = [
  "Графік погодинних відключень",
  "Прогноз погодинних відключень",
];

function kyivDateStrings() {
  const parts = new Intl.DateTimeFormat("en-CA", {
    timeZone: "Europe/Kyiv",
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
  }).formatToParts(new Date());
  const get = (type) => parts.find((p) => p.type === type)?.value ?? "";
  const today = `${get("year")}-${get("month")}-${get("day")}`;
  const tomorrowDate = new Date(`${today}T12:00:00Z`);
  tomorrowDate.setUTCDate(tomorrowDate.getUTCDate() + 1);
  const tomorrow = tomorrowDate.toISOString().slice(0, 10);
  return { today, tomorrow };
}

async function botApi(env, method, payload) {
  const response = await fetch(`https://api.telegram.org/bot${env.TELEGRAM_BOT_TOKEN}/${method}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  return response.json().catch(() => ({}));
}

async function gpvMessageIds(env) {
  const url = env.STATE_URL || DEFAULT_STATE_URL;
  try {
    const response = await fetch(url, { cf: { cacheTtl: 60 } });
    if (!response.ok) return new Set();
    const state = await response.json();
    const { today, tomorrow } = kyivDateStrings();
    const ids = new Set();
    for (const material of state.materials ?? []) {
      if (
        material.channel === "telegram" &&
        material.role === "gpv" &&
        (material.target_date === today || material.target_date === tomorrow) &&
        material.remote_id
      ) {
        ids.add(String(material.remote_id));
      }
    }
    return ids;
  } catch {
    return new Set();
  }
}

function isChannelPost(message, env) {
  const senderChat = message?.sender_chat;
  if (!senderChat) return false;
  if (senderChat.type === "channel") return true;
  return env.TELEGRAM_CHANNEL_ID && String(senderChat.id) === String(env.TELEGRAM_CHANNEL_ID);
}

async function isGroupAdmin(env, chatId, userId) {
  const result = await botApi(env, "getChatMember", { chat_id: chatId, user_id: userId });
  const status = result?.result?.status;
  return status === "administrator" || status === "creator";
}

async function deleteMessage(env, chatId, messageId) {
  const result = await botApi(env, "deleteMessage", { chat_id: chatId, message_id: messageId });
  if (!result.ok) {
    console.error("deleteMessage failed", JSON.stringify({
      chat_id: chatId,
      message_id: messageId,
      error_code: result.error_code ?? null,
      description: result.description ?? null,
    }));
  }
  return result;
}

function logDecision(decision, fields = {}) {
  console.log("moderation", JSON.stringify({ decision, ...fields }));
}

async function handleUpdate(update, env) {
  const message = update.message || update.edited_message;
  const isEdit = !update.message && Boolean(update.edited_message);
  if (!message?.chat) return;
  const chatId = message.chat.id;
  if (env.DISCUSSION_GROUP_ID && String(chatId) !== String(env.DISCUSSION_GROUP_ID)) {
    logDecision("ignored_wrong_group", { chat_id: chatId, message_id: message.message_id });
    return;
  }

  const reply = message.reply_to_message;
  if (!reply) {
    // Mirrored channel post (thread root): delete it unless it is a GPV
    // post, so the channel's Comment button survives only under GPV.
    // Edits of already-mirrored roots are ignored: the keep/delete call
    // was made when the post first arrived.
    if (isChannelPost(message, env)) {
      if (isEdit) {
        logDecision("edited_channel_post_ignore", {
          chat_id: chatId,
          message_id: message.message_id,
        });
        return;
      }
      const rootCaption = message.caption || message.text || "";
      if (GPV_CAPTION_PREFIXES.some((prefix) => rootCaption.startsWith(prefix))) {
        logDecision("gpv_root_keep", { chat_id: chatId, message_id: message.message_id });
        return;
      }
      const gpvIds = await gpvMessageIds(env);
      if (gpvIds.has(String(message.message_id))) {
        logDecision("gpv_id_keep", { chat_id: chatId, message_id: message.message_id });
        return;
      }
      logDecision("non_gpv_root_delete", {
        chat_id: chatId,
        message_id: message.message_id,
        caption_prefix: rootCaption.slice(0, 40),
      });
      await deleteMessage(env, chatId, message.message_id);
      return;
    }
    // Standalone group message: bots and admins may post freely. (Replies
    // are moderated below regardless of sender, because Telegram marks
    // admin comments sent on behalf of the channel as bot senders.)
    if (message.from?.is_bot) {
      logDecision("ignored_bot_sender", { chat_id: chatId, message_id: message.message_id });
      return;
    }
    if (message.from?.id && (await isGroupAdmin(env, chatId, message.from.id))) {
      logDecision("standalone_admin_keep", { chat_id: chatId, message_id: message.message_id });
      return;
    }
    logDecision("standalone_delete", { chat_id: chatId, message_id: message.message_id });
    await deleteMessage(env, chatId, message.message_id);
    return;
  }

  // Replies to user comments (nested) are not direct GPV comments: delete.
  if (!isChannelPost(reply, env)) {
    logDecision("nested_delete", {
      chat_id: chatId,
      message_id: message.message_id,
      reply_message_id: reply.message_id ?? null,
      reply_sender_chat_type: reply.sender_chat?.type ?? null,
    });
    await deleteMessage(env, chatId, message.message_id);
    return;
  }

  const caption = reply.caption || reply.text || "";
  if (GPV_CAPTION_PREFIXES.some((prefix) => caption.startsWith(prefix))) {
    logDecision("gpv_caption_keep", { chat_id: chatId, message_id: message.message_id, reply_message_id: reply.message_id });
    return;
  }

  const gpvIds = await gpvMessageIds(env);
  if (gpvIds.has(String(reply.message_id))) {
    logDecision("gpv_id_keep", { chat_id: chatId, message_id: message.message_id, reply_message_id: reply.message_id });
    return;
  }

  logDecision("non_gpv_delete", {
    chat_id: chatId,
    message_id: message.message_id,
    reply_message_id: reply.message_id,
    caption_prefix: caption.slice(0, 40),
  });
  await deleteMessage(env, chatId, message.message_id);
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    if (request.method !== "POST" || url.pathname !== "/telegram") {
      return new Response("not found", { status: 404 });
    }
    const secret = env.WEBHOOK_SECRET;
    if (!secret) {
      // Fail closed: an unconfigured secret must never accept arbitrary updates.
      console.error("moderation: WEBHOOK_SECRET is not configured; refusing updates");
      return new Response("server misconfigured", { status: 500 });
    }
    const header = request.headers.get("x-telegram-bot-api-secret-token");
    if (header !== secret) {
      return new Response("unauthorized", { status: 401 });
    }
    let update;
    try {
      update = await request.json();
    } catch {
      return Response.json({ ok: true });
    }
    try {
      await handleUpdate(update, env);
    } catch (error) {
      console.error("moderation handler failed", error);
    }
    return Response.json({ ok: true });
  },
};
