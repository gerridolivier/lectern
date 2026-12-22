// Direct messages. Many universities turn messaging off.
import { MoodleError } from "../core/errors.js";
import { epoch, plain } from "../core/text.js";

const other = (client, members = []) => members.find((m) => m.id !== client.userid) ?? members[0];
const oneLine = (html) => plain(html).slice(0, 140);

// null means messaging is turned off here.
export async function conversations(client) {
  let list;
  try {
    ({ conversations: list = [] } = await client.call("core_message_get_conversations", { userid: client.userid, limitnum: 50 }));
  } catch (error) {
    if (error instanceof MoodleError && error.code === "disabled") return null;
    throw error;
  }
  return list.map((c) => {
    const last = c.messages?.[0];
    return {
      id: c.id,
      name: plain(c.name) || plain(other(client, c.members)?.fullname) || "Conversation",
      unread: Number(c.unreadcount) || 0,
      last: last ? oneLine(last.text) : "",
      time: epoch(last?.timecreated),
    };
  });
}

export async function conversation(client, id) {
  const { members = [], messages = [] } = await client.call("core_message_get_conversation_messages",
    { currentuserid: client.userid, convid: id, limitnum: 100, newest: true });
  const names = new Map(members.map((m) => [m.id, plain(m.fullname)]));
  return {
    name: plain(other(client, members)?.fullname) || "Conversation",
    messages: messages.map((m) => ({
      id: m.id,
      mine: m.useridfrom === client.userid,
      author: names.get(m.useridfrom) || "",
      textHtml: m.text || "",
      time: epoch(m.timecreated),
    })).sort((a, b) => (a.time ?? 0) - (b.time ?? 0) || a.id - b.id),
  };
}
