"use strict";
// The API reference. It is drawn from openapi.json, the description of the API that is served beside
// this page, and holds no words of its own about any operation. Nothing is kept in the browser.

const ICONS = {{icons}};
/** What stands in the description for the address of this deployment. */
const ADDRESS = "https://api.example.com";
const ORIGIN = new URL(".", location.href).href.replace(/\/$/, "");
const SIGNS = { get: "arrow-down-left", post: "arrow-up-right", put: "square-pen", patch: "square-pen", delete: "x" };
/** The picture of each part. A part that is not named here has none of its own. */
const PICTURES = {
  Overview: "book-open",
  Authentication: "lock",
  Errors: "triangle-alert",
  Lists: "list",
  Streaming: "radio",
  Assistants: "bot",
  Threads: "messages-square",
  Messages: "message-square",
  Runs: "circle-play",
  Inference: "sparkles",
  Actions: "list-checks",
  MCP: "plug",
  Scratchpads: "notebook-pen",
  Memory: "brain",
  Files: "file-text",
  "Vector Stores": "database",
  "Coding workspaces": "folder-git-2",
  "Git links": "git-branch",
  "Git repositories": "book-marked",
  "Coding network credentials": "lock-keyhole",
  "Coding capabilities": "gauge",
  "Provider Keys": "key-round",
  "API Keys": "key",
  Usage: "chart-column",
  Health: "activity",
  Users: "users",
  Admin: "shield-check",
  "Tools: Web Browsing": "globe",
  "Tools: Sandbox Authorization": "monitor",
  Services: "clipboard-check",
};

const $ = (found) => document.querySelector(found);
const content = $("#content");
const contents = $("#contents");
const search = $("#search");

// --- elements ---------------------------------------------------------------------------------------

/** An element with its attributes and what it holds. Text is always text, never markup. */
function h(tag, given, ...held) {
  const made = document.createElement(tag);
  for (const [name, value] of Object.entries(given || {})) {
    if (name.startsWith("on")) made.addEventListener(name.slice(2), value);
    else if (value !== undefined && value !== false) made.setAttribute(name, value === true ? "" : value);
  }
  made.append(...held.flat(Infinity).filter((each) => each || each === 0));
  return made;
}

function icon(name, kind) {
  const space = "http://www.w3.org/2000/svg";
  const made = document.createElementNS(space, "svg");
  made.setAttribute("viewBox", "0 0 24 24");
  made.setAttribute("aria-hidden", "true");
  if (kind) made.setAttribute("class", kind);
  for (const [tag, shape] of ICONS[name] || ICONS.braces) {
    const drawn = document.createElementNS(space, tag);
    for (const [attribute, value] of Object.entries(shape)) drawn.setAttribute(attribute, value);
    made.append(drawn);
  }
  return made;
}

const pill = (method) =>
  h("span", { class: `method ${method}` }, icon(SIGNS[method]), method.toUpperCase());

const slug = (title) => title.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "");

function copier(text, label) {
  const button = h("button", { class: "copy", type: "button", "aria-label": label, title: label }, icon("copy"));
  button.addEventListener("click", () => copied(button, text()));
  return button;
}

async function copied(button, text) {
  const shown = button.querySelector("svg");
  try {
    await navigator.clipboard.writeText(text);
  } catch {
    // Without a safe connection a page has no clipboard: the old way still works there.
    const held = h("textarea", { readonly: true }, text);
    document.body.append(held);
    held.select();
    document.execCommand("copy");
    held.remove();
    button.focus();
  }
  const done = icon("check");
  shown.replaceWith(done);
  setTimeout(() => done.replaceWith(icon("copy")), 1500);
}

// --- words ------------------------------------------------------------------------------------------

function link(address, held) {
  const inside = address.match(/^(?:\/mydocs)?#(.+)$/);
  if (inside) return h("a", { href: `#${inside[1]}` }, held);
  return /^https?:\/\//.test(address) ? h("a", { href: address, rel: "noopener" }, held) : held;
}

/** Code, bold words and links within a line. */
function inline(text) {
  const made = [];
  let from = 0;
  for (const found of text.matchAll(/`([^`]+)`|\*\*([^*]+)\*\*|\[([^\]]+)\]\(([^)\s]+)\)/g)) {
    made.push(text.slice(from, found.index));
    if (found[1]) made.push(h("code", { class: "inline" }, found[1]));
    else if (found[2]) made.push(h("strong", null, inline(found[2])));
    else made.push(link(found[4], inline(found[3])));
    from = found.index + found[0].length;
  }
  return [...made, text.slice(from)];
}

/** The blocks of a text: paragraphs, lists, tables, headings and code. */
function written(text) {
  const made = [];
  const lines = text.split("\n");
  const until = (ends) => {
    const taken = [];
    while (lines.length && !ends(lines[0])) taken.push(lines.shift());
    return taken;
  };
  while (lines.length) {
    const line = lines[0];
    if (!line.trim()) lines.shift();
    else if (line.startsWith("```")) {
      const language = lines.shift().slice(3) || "stream";
      const code = until((each) => each.startsWith("```")).join("\n");
      lines.shift();
      made.push(card({ title: TITLES[language], code, language }));
    } else if (line.startsWith("#")) made.push(h("h2", null, inline(lines.shift().replace(/^#+ /, ""))));
    else if (line.startsWith("|")) {
      const rows = until((each) => !each.startsWith("|")).map((row) => row.slice(1, -1).split("|"));
      const cells = (row, tag) => h("tr", null, row.map((cell) => h(tag, null, inline(cell.trim()))));
      made.push(
        h("div", { class: "scrolls" },
          h("table", null,
            h("thead", null, cells(rows[0], "th")),
            h("tbody", null, rows.slice(2).map((row) => cells(row, "td"))))),
      );
    } else if (line.startsWith("- ")) {
      const items = until((each) => !each.trim()).join("\n").split(/\n?^- /m).slice(1);
      made.push(h("ul", null, items.map((item) => h("li", null, inline(item.replace(/\s*\n\s*/g, " "))))));
    } else made.push(h("p", null, inline(until((each) => !each.trim() || /^(```|\||- |#)/.test(each)).join(" "))));
  }
  return made;
}

// --- code -------------------------------------------------------------------------------------------

const TITLES = { bash: "Shell", shell: "cURL", python: "Python", json: "JSON", stream: "Stream" };
const QUOTED = /"(?:[^"\\]|\\.)*"/.source;
/** What each language is made of: the kind of a piece, and how it looks. The first that fits counts. */
const LANGUAGES = {
  json: [
    ["k", new RegExp(`${QUOTED}(?=\\s*:)`)],
    ["s", new RegExp(QUOTED)],
    ["n", /-?\b\d+(?:\.\d+)?\b|\b(?:true|false|null)\b/],
    ["p", /[{}[\],:]/],
  ],
  bash: [
    ["c", /(?<=^|\s)#.*/],
    ["json", /(?<=-d )'(?:[^'])*'/],
    ["s", new RegExp(`'[^']*'|${QUOTED}`)],
    ["e", /\\$/],
    ["w", /(?<=^|[\n|&;] *)(?:curl|pip|export|python)\b/],
    ["o", /(?<=\s)-{1,2}[A-Za-z][\w-]*/],
  ],
  python: [
    ["c", /#.*/],
    ["s", /(?<!\w)[fr]?"(?:""[\s\S]*?""|(?:[^"\\\n]|\\.)*)"/],
    ["o", /\b(?:from|import|for|in|if|elif|else|def|class|return|with|as|async|await|not|and|or|is|while|try|except|raise|lambda|None|True|False)\b/],
    ["n", /\b\d[\d_]*(?:\.\d+)?\b/],
    ["w", /\b[A-Za-z_]\w*(?=\()/],
    ["k", /\b[a-z_]\w*(?==[^=])/],
  ],
};
LANGUAGES.shell = LANGUAGES.bash;
LANGUAGES.stream = [["o", /^(?:data|event|id)(?=:)/], ...LANGUAGES.json];

function coloured(code, language) {
  const kinds = LANGUAGES[language];
  if (!kinds) return [code];
  const pattern = new RegExp(kinds.map(([, look]) => `(${look.source})`).join("|"), "gm");
  const made = [];
  let from = 0;
  for (const found of code.matchAll(pattern)) {
    const kind = kinds[found.slice(1).findIndex((each) => each !== undefined)][0];
    made.push(code.slice(from, found.index));
    if (kind === "json") made.push(h("span", { class: "s" }, "'"), coloured(found[0].slice(1, -1), "json"), h("span", { class: "s" }, "'"));
    else made.push(h("span", { class: kind }, found[0]));
    from = found.index + found[0].length;
  }
  return [...made, code.slice(from)];
}

/** JSON as a person writes it: what is short stands on one line. */
function pretty(value, indent = "") {
  if (value === null || typeof value !== "object") return JSON.stringify(value);
  const within = `${indent}  `;
  const [open, close] = Array.isArray(value) ? "[]" : "{}";
  const rows = Object.entries(value).map(([name, held]) => (open === "[" ? "" : `${JSON.stringify(name)}: `) + pretty(held, within));
  const line = open + rows.join(", ") + close;
  if (!rows.length || ((indent || open === "[") && !line.includes("\n") && indent.length + line.length <= 48)) return line;
  return `${open}\n${rows.map((row) => within + row).join(",\n")}\n${indent}${close}`;
}

/** A card with code: its sign or a status, its title or the choice of one, and a button to copy it. */
function card({ title, code, language, tile, names, picks }) {
  return h("section", { class: "card", "aria-label": title },
    h("header", null, tile, h("span", { class: "title" }, names || title), picks, copier(() => code, `Copy: ${title}`)),
    h("pre", { tabindex: 0 }, h("code", null, coloured(code, language))));
}

function pick(label, chosen, options, choose) {
  const list = h("select", { "aria-label": label },
    options.map(([value, name]) => h("option", { value, selected: value === chosen }, name)));
  list.addEventListener("change", () => choose(list.value));
  return h("span", { class: "picks" }, list, icon("chevron-down"));
}

// --- the description --------------------------------------------------------------------------------

let api = null;
/** Every part of the reference in its order, and each by its name in the address. */
const parts = [];
const named = new Map();

function add(part) {
  let name = slug(part.title) || "part";
  while (named.has(name)) name += "-2";
  named.set(name, Object.assign(part, { slug: name }));
  parts.push(part);
  return part;
}

function read() {
  for (const text of (api.info.description || "").split(/^## /m).slice(1)) {
    const [title, ...rest] = text.split("\n");
    add({ kind: "page", group: "Start here", title, label: title, tag: title, text: rest.join("\n") });
  }
  const calls = Object.entries(api.paths).flatMap(([path, item]) =>
    Object.entries(item).map(([method, call]) => ({ path, method, call, order: call["x-order"] ?? Infinity })));
  calls.sort((one, other) => one.order - other.order);
  const tags = new Map((api.tags || []).map((tag) => [tag.name, tag]));
  const groups = (api["x-tagGroups"] || []).map((group) => ({ ...group }));
  const known = new Set(groups.flatMap((group) => group.tags));
  const others = [...new Set(calls.map(({ call }) => call.tags?.[0] || "Other"))].filter((tag) => !known.has(tag));
  if (others.length) groups.push({ name: "More", tags: others });
  for (const group of groups)
    for (const tag of group.tags) {
      const about = tags.get(tag) || {};
      const label = about["x-displayName"] || tag;
      const own = add({ kind: "resource", group: group.name, title: label, label, tag, text: about.description || "" });
      own.calls = calls
        .filter(({ call }) => (call.tags?.[0] || "Other") === tag)
        .map(({ path, method, call }) => {
          const title = call.summary || `${method.toUpperCase()} ${path}`;
          return add({
            kind: "call", group: group.name, of: own, tag, path, method, call, title,
            label: call["x-displayName"] || title, text: call.description || "",
          });
        });
    }
}

/** A schema without its reference, and the name that it had. */
function resolved(schema = {}) {
  let name;
  while (schema.$ref) {
    name = schema.$ref.split("/").pop();
    schema = api.components.schemas[name] || {};
  }
  return { ...schema, name: name || schema.title };
}

const choices = (schema) => (schema.anyOf || schema.oneOf || []).map(resolved);
const isNull = (schema) => schema.type === "null";

/** What kind of value a field takes, in words. */
function kind(given) {
  const schema = resolved(given);
  const several = choices(schema);
  if (several.length) return [...new Set(several.map(kind))].sort((a, b) => (a === "null") - (b === "null")).join(" or ");
  if (Array.isArray(schema.type)) return schema.type.join(" or ");
  if (schema.type === "array") {
    const held = kind(schema.items || {});
    return held === "any" ? "array" : `array of ${held.replace(/^(\w+)$/, "$1s")}`;
  }
  if (schema.format === "binary" || schema.contentMediaType) return "file";
  return schema.type || (schema.properties ? "object" : typeof schema.const === "string" || schema.enum ? "string" : "any");
}

/** The objects that a value holds: one, or several forms to choose from. */
function objects(given) {
  const schema = resolved(given);
  if (schema.type === "array") return objects(schema.items || {});
  if (schema.properties && Object.keys(schema.properties).length) return [schema];
  return choices(schema).filter((each) => !isNull(each)).flatMap(objects);
}

/** What a field takes besides its words: its values, and in a request its default and its limits. */
function limits(given, asked) {
  const schema = resolved(given);
  const one = choices(schema).find((each) => !isNull(each)) || schema;
  const held = one.type === "array" ? resolved(one.items || {}) : one;
  const said = [];
  const code = (value) => h("code", { class: "inline" }, typeof value === "string" ? value : JSON.stringify(value));
  if (asked && !["null", '""', "{}", "[]"].includes(JSON.stringify(schema.default ?? null))) said.push(["Default: ", code(schema.default)]);
  if (held.enum?.length > 1) said.push(["One of ", held.enum.flatMap((value, place) => [place ? ", " : "", code(value)])]);
  if (asked) said.push(range(one));
  return said.filter(Boolean).flatMap((each, place) => [place ? " · " : "", each]);
}

/** The least and the most that a value may be, or may hold. What every value fulfils isn't said. */
function range(schema) {
  const of = "maxLength" in schema || "minLength" in schema ? " characters" : "maxItems" in schema || "minItems" in schema ? " entries" : "";
  const counted = (value) => value.toLocaleString("en");
  const least = schema.minimum ?? schema.minLength ?? schema.minItems;
  let most = schema.maximum ?? schema.maxLength ?? schema.maxItems;
  if (most > Number.MAX_SAFE_INTEGER) most = undefined;
  if (schema.exclusiveMinimum !== undefined) return `More than ${counted(schema.exclusiveMinimum)}${most ? `, at most ${counted(most)}` : ""}`;
  if (least > (of ? 1 : 0) || (least === 0 && most)) return `${most ? `${counted(least)} to ${counted(most)}` : `At least ${counted(least)}`}${of}`;
  return most && `At most ${counted(most)}${of}`;
}

// --- one part ---------------------------------------------------------------------------------------

/** The rows of some fields: the ones in use, and folded the ones that have no effect. */
function rows(fields, marks, above = []) {
  const used = fields.filter(({ schema }) => !schema.deprecated);
  const unused = fields.filter(({ schema }) => schema.deprecated);
  return [
    used.map((field) => row(field, marks, above)),
    unused.length > 0 && folded(`Not used (${unused.length})`, () => unused.map((field) => row(field, marks, above)), "unused"),
  ];
}

const fieldsOf = (model) =>
  Object.entries(model.properties).map(([name, schema]) => ({ name, schema, required: (model.required || []).includes(name) }));

function folded(label, make, kindOf) {
  const inside = h("div", { class: "within" });
  const made = h("details", { class: kindOf }, h("summary", null, icon("chevron-right"), label), inside);
  made.addEventListener("toggle", () => inside.childNodes.length || inside.append(...[make()].flat(Infinity).filter(Boolean)));
  return made;
}

/** One field: its name, its kind, its words, and behind a button the fields that it holds. */
function row({ name, schema, required, description }, marks, above) {
  const inner = objects(schema).filter((model) => !above.includes(model.name));
  const words = description || schema.description || resolved(schema).description || "";
  const more = limits(schema, marks);
  return h("div", { class: "field" },
    h("div", { class: "name" }, h("code", null, name), ": ", marks && !required && "optional ", kind(schema)),
    words && h("p", null, inline(words)),
    more.length > 0 && h("p", { class: "more" }, more),
    inner.length > 0 && folded(inner.length > 1 ? "Show its forms" : "Show its fields", () => forms(inner, marks, above)));
}

function forms(models, marks, above = []) {
  return models.map((model) => [
    models.length > 1 && h("p", { class: "choice" }, spaced(model.name || "Object")),
    rows(fieldsOf(model), marks, [...above, model.name]),
  ]);
}

/** The name of a model as words: "NativeAttachmentCreate" is "Native attachment create". */
const spaced = (name) => name.replace(/(?<=[a-z])(?=[A-Z])/g, " ").replace(/(?<= )[A-Z](?=[a-z])/g, (each) => each.toLowerCase());

/** The status and the answer of a call that worked: the one that holds something, where there are several. */
function success(call) {
  const all = Object.entries(call.responses || {}).filter(([status]) => status.startsWith("2"));
  return all.find(([, answer]) => answer.content) || all[0] || ["200", {}];
}

const PLACES = [["path", "Path parameters"], ["query", "Query parameters"], ["header", "Headers"]];
const parametersOf = (call, place) =>
  (call.parameters || []).filter((each) => each.in === place).map((each) => ({ ...each, schema: each.schema || {} }));

function fieldsIn(part) {
  const { call } = part;
  const made = PLACES.map(([place, title]) => [title, parametersOf(call, place)])
    .map(([title, held]) => held.length > 0 && [h("h2", null, title), rows(held, true)]);
  const body = Object.entries(call.requestBody?.content || {})[0];
  if (body) {
    // The form that the first example has comes first.
    const sent = Object.values(body[1].examples || {})[0]?.value || body[1].example || {};
    const fits = (model) => (model.required || []).every((name) => name in sent);
    const models = objects(body[1].schema).sort((one, other) => fits(other) - fits(one));
    made.push(h("h2", null, body[0] === "application/json" ? "Body" : "Form data"),
      models.length > 1 && h("p", { class: "nothing" }, "One of these forms:"),
      models.length ? forms(models, true) : h("p", { class: "nothing" }, "A JSON object, as in the example."));
  }
  const [status, answer] = success(call);
  const kinds = Object.keys(answer.content || {});
  made.push(h("h2", null, "Returns"));
  if (kinds.includes("text/event-stream")) {
    made.push(h("p", { class: "nothing" }, "A stream of server-sent events.", kinds.length > 1 && " The answer without a stream is JSON, as in its example."));
  }
  const schema = answer.content?.["application/json"]?.schema;
  if (schema) {
    const models = objects(schema);
    if (resolved(schema).type === "array" && models.length) made.push(h("p", { class: "nothing" }, "An array. Each entry has:"));
    made.push(models.length ? forms(models, false) : !kinds.includes("text/event-stream") && h("p", { class: "nothing" }, "JSON, as in the example."));
  } else if (!kinds.length) made.push(h("p", { class: "nothing" }, `Nothing: the status ${status} says that it is done.`));
  return made;
}

/** The language of the examples, for as long as the page is open. */
let language = "Shell";

const samplesOf = (part, name) =>
  (part.call["x-codeSamples"] || []).filter((each) => each["x-example"] === name);

/** The names of an operation's examples, or one without a name. */
function examplesOf(part) {
  const all = [...new Set((part.call["x-codeSamples"] || []).map((each) => each["x-example"]))];
  const titles = {};
  for (const held of [part.call.requestBody, success(part.call)[1]])
    for (const given of Object.values(held?.content || {}))
      for (const [name, example] of Object.entries(given.examples || {})) titles[name] = example.summary;
  return all.map((name) => [name, titles[name] || name]);
}

function answerOf(part, name) {
  const [status, answer] = success(part.call);
  for (const [type, given] of Object.entries(answer.content || {})) {
    const value = given.examples ? given.examples[name]?.value : given.example;
    if (value === undefined) continue;
    const stream = type === "text/event-stream";
    return { status, code: stream ? value : pretty(value), language: stream ? "stream" : "json" };
  }
  return { status };
}

const sourceOf = (sample) => sample.source.replaceAll("$ENTITIES_BASE_URL", ORIGIN);

function codesOf(part) {
  const all = examplesOf(part);
  let chosen = all[0]?.[0];
  const held = h("div", { class: "sticks" });
  const draw = () => {
    const samples = samplesOf(part, chosen);
    const sample = samples.find((each) => each.lang === language) || samples[0];
    if (!sample) return;
    // The lists are drawn anew with the rest: the one that was used keeps the focus.
    const choice = (label, chosen, options, take) => options.length > 1 && pick(label, chosen, options, (value) => {
      take(value);
      draw();
      held.querySelector(`select[aria-label=${label}]`)?.focus();
    });
    const names = choice("Example", chosen, all, (value) => { chosen = value; });
    const picks = choice("Language", sample.lang, samples.map((each) => [each.lang, TITLES[each.lang.toLowerCase()]]), (value) => { language = value; });
    const answer = answerOf(part, chosen);
    held.replaceChildren(
      card({
        title: part.title,
        tile: h("span", { class: `tile ${part.method}` }, icon(SIGNS[part.method])),
        code: sourceOf(sample), language: sample.lang.toLowerCase(), names, picks,
      }),
      ...(answer.code ? [card({ title: "Response", tile: h("span", { class: "status" }, answer.status), ...answer })] : []),
    );
  };
  draw();
  return h("div", { class: "codes" }, held);
}

/** The whole part as Markdown, to hand to a person or a program. */
function markdownOf(part) {
  const lines = [`# ${part.title}`];
  const say = (text) => lines.push("", text.trim().replaceAll("(/mydocs#", `(${ORIGIN}/mydocs#`));
  if (part.kind === "call") say(`\`${part.method.toUpperCase()} ${part.path}\``);
  say(part.text);
  if (part.kind === "resource") say(part.calls.map((each) => `- [${each.title}](/mydocs#${each.slug}): \`${each.method.toUpperCase()} ${each.path}\``).join("\n"));
  if (part.kind !== "call") return `${lines.join("\n")}\n`;
  // The fields that have an effect, each with those that it holds.
  const listed = (fields, marks, above, indent) => fields.filter(({ schema }) => !schema.deprecated).flatMap(({ name, schema, required, description }) => [
    `${indent}- \`${name}\` (${marks && !required ? "optional " : ""}${kind(schema)}): ${description || schema.description || ""} ${h("p", null, limits(schema, marks)).textContent}`.trimEnd(),
    ...objects(schema).filter((model) => !above.includes(model.name)).flatMap((model) => listed(fieldsOf(model), marks, [...above, model.name], `${indent}  `)),
  ]);
  const list = (title, fields, marks, above = []) => fields.length && say(`## ${title}\n\n${listed(fields, marks, above, "").join("\n")}`);
  const { call } = part;
  for (const [place, title] of PLACES) list(title, parametersOf(call, place), true);
  for (const given of Object.values(call.requestBody?.content || {}))
    for (const [at, model] of objects(given.schema).entries()) list(at ? "Or this body" : "Body", fieldsOf(model), true, [model.name]);
  for (const model of objects(success(call)[1].content?.["application/json"]?.schema || {})) list("Returns", fieldsOf(model), false, [model.name]);
  for (const [name, title] of examplesOf(part)) {
    lines.push("", `## ${name ? `Example: ${title}` : "Example"}`);
    for (const sample of samplesOf(part, name)) lines.push("", `\`\`\`${sample.lang === "Shell" ? "bash" : "python"}`, sourceOf(sample), "```");
    const answer = answerOf(part, name);
    if (answer.code) lines.push("", `Response, status ${answer.status}:`, "", `\`\`\`${answer.language === "json" ? "json" : ""}`, answer.code.trimEnd(), "```");
  }
  return `${lines.join("\n")}\n`;
}

const tryAt = ({ tag, call }) => `mydocs/try#/${tag.trim().replace(/\s/g, "%20")}/${call.operationId}`;

function drawn(part) {
  const place = parts.indexOf(part);
  const [before, after] = [parts[place - 1], parts[place + 1]];
  const beside = (to, word) => to && h("a", { href: `#${to.slug}`, class: word.toLowerCase() }, word, h("b", null, to.title));
  const [lead, ...rest] = part.text.trim().split(/\n\n+/);
  const further = rest.join("\n\n");
  const markdown = h("button", { class: "quiet", type: "button" }, icon("copy"), "Copy Markdown");
  markdown.addEventListener("click", () => copied(markdown, markdownOf(part)));
  const trail = [part.group, part.of && h("a", { href: `#${part.of.slug}` }, part.of.title)].filter(Boolean);
  const header = h("header", null,
    h("p", { class: "trail" }, trail.flatMap((each, at) => [at > 0 && icon("chevron-right"), h("span", null, each)])),
    h("div", { class: "headed" },
      h("h1", { tabindex: -1 }, part.title),
      markdown,
      part.kind === "call" && part.call.operationId && h("a", { class: "quiet", href: tryAt(part) }, "Try it", icon("arrow-up-right"))),
    lead && h("div", { class: "lead" }, h("p", null, inline(lead.replace(/\n/g, " ")))),
    part.kind === "call" && h("div", { class: "called" }, pill(part.method), h("span", { class: "path" }, part.path)));
  return h("article", { class: "part" },
    header,
    further && h("div", { class: part.kind === "call" ? "words" : "words alone" }, written(further)),
    part.kind === "resource" && h("ul", { class: "calls words alone" }, part.calls.map((each) =>
      h("li", null, h("a", { href: `#${each.slug}` }, pill(each.method), h("b", null, each.title), h("span", { class: "path" }, each.path))))),
    part.kind === "call" && [codesOf(part), h("div", { class: "fields" }, fieldsIn(part))],
    h("footer", null, beside(before, "Previous"), beside(after, "Next")));
}

// --- the side bar and the way through the parts -----------------------------------------------------

function entry(part) {
  const inner = part.kind === "resource" && part.calls.length > 0;
  const made = h("a", { href: `#${part.slug}`, "aria-expanded": inner ? "false" : undefined },
    part.kind === "call" ? icon(SIGNS[part.method], `sign ${part.method}`) : icon(PICTURES[part.tag]),
    h("span", null, part.label),
    inner && icon("chevron-right", "turn"));
  part.entry = made;
  // The part that is shown folds and unfolds its list; another one is opened first.
  if (inner) made.addEventListener("click", (event) => {
    if (now !== part) return;
    event.preventDefault();
    unfold(part, made.getAttribute("aria-expanded") !== "true");
  });
  return h("li", null, made, inner && h("ul", { hidden: true }, part.calls.map(entry)));
}

function unfold(part, open) {
  part.entry.setAttribute("aria-expanded", String(open));
  part.entry.nextSibling.hidden = !open;
}

function list() {
  const shown = parts.filter((part) => part.kind !== "call");
  const groups = [...new Set(shown.map((part) => part.group))];
  contents.replaceChildren(...groups.map((name, place) =>
    h("section", { "aria-labelledby": `group-${place}` },
      h("h2", { id: `group-${place}` }, name),
      h("ul", null, shown.filter((part) => part.group === name).map(entry)))));
}

let now = null;

/** The part that the address names: by its own name, or by its operation as other readers write it. */
function wanted() {
  const name = location.hash.slice(1);
  const operation = name.split("/").pop();
  return named.get(name) || parts.find((part) => operation && part.call?.operationId === operation) || parts[0];
}

function go(first) {
  const part = wanted();
  if (!part || part === now) return;
  now?.entry?.removeAttribute("aria-current");
  now = part;
  const open = part.of || (part.kind === "resource" ? part : null);
  for (const each of parts) if (each.entry?.nextSibling) unfold(each, each === open);
  part.entry.setAttribute("aria-current", "page");
  part.entry.scrollIntoView({ block: first ? "center" : "nearest" });
  menu(false);
  document.title = `${part.title} | Project David API`;
  content.replaceChildren(drawn(part));
  scrollTo(0, 0);
  if (!first) content.querySelector("h1").focus({ preventScroll: true });
}

const menuButton = $(".menu");
function menu(open) {
  document.body.classList.toggle("opened", open);
  menuButton.setAttribute("aria-expanded", String(open));
}

// --- the search -------------------------------------------------------------------------------------

const asked = search.querySelector("input");
const found = search.querySelector("ul");
const nothing = search.querySelector(".none");

/** What a part is found by, the best first. */
function sought(part) {
  if (!part.sought) {
    const names = part.kind !== "call" ? [] : [
      ...(part.call.parameters || []).map((each) => each.name),
      ...Object.values(part.call.requestBody?.content || {}).flatMap((given) => objects(given.schema).flatMap((model) => Object.keys(model.properties))),
    ];
    part.sought = [part.title, `${part.of?.title || part.group} ${part.label}`, `${part.method || ""} ${part.path || ""}`, names.join(" "), part.text]
      .map((text) => text.toLowerCase());
  }
  return part.sought;
}

function matches(text) {
  const words = text.toLowerCase().split(/\s+/).filter(Boolean);
  if (!words.length) return parts.filter((part) => part.kind !== "call");
  const value = (part) => {
    let sum = 0;
    for (const word of words) {
      const place = sought(part).findIndex((held) => held.includes(word));
      if (place < 0) return Infinity;
      sum += place * 4 + (sought(part)[place].startsWith(word) ? 0 : 1);
    }
    return sum;
  };
  return parts.map((part) => [value(part), part]).filter(([sum]) => sum < Infinity)
    .sort(([one], [other]) => one - other).slice(0, 30).map(([, part]) => part);
}

/** The focus stays where the words are typed, and the field names the entry that Enter opens. */
function choose(step) {
  const all = [...found.querySelectorAll("a")];
  if (!all.length) return asked.removeAttribute("aria-activedescendant");
  const at = all.findIndex((each) => each.getAttribute("aria-selected") === "true");
  const next = all[(at + step + all.length) % all.length];
  all[at]?.setAttribute("aria-selected", "false");
  next.setAttribute("aria-selected", "true");
  next.scrollIntoView({ block: "nearest" });
  asked.setAttribute("aria-activedescendant", next.id);
}

function look() {
  const all = matches(asked.value);
  found.replaceChildren(...all.map((part, place) =>
    h("li", { role: "none" }, h("a", { href: `#${part.slug}`, id: `found-${place}`, role: "option", "aria-selected": "false", tabindex: -1, onclick: () => search.close() },
      part.kind === "call" ? icon(SIGNS[part.method], part.method) : icon(PICTURES[part.tag]),
      h("span", null, part.title, h("small", null, part.kind === "call" ? `${part.method.toUpperCase()} ${part.path}` : part.group))))));
  nothing.textContent = all.length ? "" : "Nothing has these words.";
  asked.setAttribute("aria-expanded", String(all.length > 0));
  found.scrollTop = 0;
  choose(1);
}

function openSearch() {
  if (!api || search.open) return;
  asked.value = "";
  look();
  search.showModal();
}

// --- the page ---------------------------------------------------------------------------------------

for (const each of document.querySelectorAll("[data-icon]")) each.prepend(icon(each.dataset.icon));
if (/Mac|iPhone|iPad/.test(navigator.platform)) $(".find kbd").textContent = "⌘";
menuButton.addEventListener("click", () => menu(!document.body.classList.contains("opened")));
content.addEventListener("click", () => menu(false));
$(".find").addEventListener("click", openSearch);
$(".skip").addEventListener("click", (event) => { event.preventDefault(); content.focus(); });
asked.addEventListener("input", look);
search.addEventListener("click", (event) => event.target === search && search.close());
search.addEventListener("keydown", (event) => {
  if (event.key === "ArrowDown" || event.key === "ArrowUp") { event.preventDefault(); choose(event.key === "ArrowDown" ? 1 : -1); }
  if (event.key === "Enter") { event.preventDefault(); found.querySelector("a[aria-selected=true]")?.click(); }
});
addEventListener("keydown", (event) => {
  const typing = /^(INPUT|TEXTAREA|SELECT)$/.test(event.target.tagName);
  if ((event.key.toLowerCase() === "k" && (event.ctrlKey || event.metaKey)) || (event.key === "/" && !typing)) { event.preventDefault(); openSearch(); }
  if (event.key === "Escape") menu(false);
});
addEventListener("hashchange", () => go(false));

(async () => {
  content.replaceChildren(h("p", { class: "lead", role: "status" }, "Loading the reference…"));
  try {
    const answer = await fetch("openapi.json");
    if (!answer.ok) throw new Error(`status ${answer.status}`);
    const text = await answer.text();
    api = JSON.parse(text.replaceAll(ADDRESS, ORIGIN).replaceAll(ADDRESS.replace("http", "ws"), ORIGIN.replace("http", "ws")));
  } catch (failed) {
    content.replaceChildren(h("p", { class: "lead", role: "alert" }, `The description of the API could not be read (${failed.message}). `,
      h("a", { href: "openapi.json" }, "Open it yourself"), " or load the page again."));
    return;
  }
  read();
  list();
  go(true);
})();
