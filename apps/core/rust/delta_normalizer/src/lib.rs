use pyo3::prelude::*;
use pyo3::types::{PyDict, PyList};

// ── State constants (same numeric values as C extension) ──────────────────────
const ST_CONTENT: u8 = 0;
const ST_THINK: u8 = 1;
const ST_PLAN: u8 = 2;
const ST_DECISION: u8 = 3;
const ST_FC: u8 = 4;
const ST_TOOL_CALL_XML: u8 = 5;
const ST_TOOL_CODE_XML: u8 = 6;
const ST_MD_JSON_BLOCK: u8 = 7;
const ST_NAKED_JSON: u8 = 8;
// The states in which the Python caller reads the forms of models' own calls.
const ST_NATIVE: u8 = 9;
const ST_NATIVE_IN_THINK: u8 = 10;

// ── Tag constants ─────────────────────────────────────────────────────────────
const FC_START: &str = "<fc>";
const FC_END: &str = "</fc>";
const TC_START: &str = "<tool_call>";
const TC_END: &str = "</tool_call>";
const TCODE_START: &str = "<tool_code>";
const TCODE_END: &str = "</tool_code>";
const MD_JSON_START: &str = "```json";
const MD_END: &str = "```";
const TH_START: &str = "<think>";
const TH_END: &str = "</think>";
const DEC_START: &str = "<decision>";
const DEC_END: &str = "</decision>";
const PLAN_START: &str = "<plan>";
const PLAN_END: &str = "</plan>";

// What a call in its model's own form may begin with. The caller reads on from there, and gives
// back what is no call; Core's <fc> is among them for a model may put its form inside.
const NATIVE_OPENERS: &[&str] = &[
    FC_START,
    TC_START,
    "<function=",
    "<TOOLCALL>",
    "<tool_calls>",
    "<|",
    "<｜",
    "</｜DSML｜",
    "</|DSML|",
    "<?DSML?",
    "</?DSML?",
    MISTRAL_OPENER,
];
const MISTRAL_OPENER: &str = "[TOOL_CALLS]";
// And what may do so only where it opens the reply.
const REPLY_OPENERS: &[&str] = &["[", "functools[", "to=functions."];

// The other tags of the content state.
const CONTENT_TAG_TABLE: &[(&str, u8)] = &[
    (TCODE_START, ST_TOOL_CODE_XML),
    (MD_JSON_START, ST_MD_JSON_BLOCK),
    (TH_START, ST_THINK),
    (DEC_START, ST_DECISION),
    (PLAN_START, ST_PLAN),
];

// ── Event ─────────────────────────────────────────────────────────────────────
struct Event {
    ev_type: &'static str,
    content: String,
    run_id: String,
}

// ── Processing context ────────────────────────────────────────────────────────
struct Ctx {
    buf: String,
    state: u8,
    json_depth: i32,
    het: bool,   // has_emitted_text
    xtb: String, // xml_tool_buffer
    run_id: String,
    events: Vec<Event>,
}

impl Ctx {
    #[inline]
    fn push(&mut self, ev_type: &'static str, content: String) {
        self.events.push(Event {
            ev_type,
            content,
            run_id: self.run_id.clone(),
        });
    }

    #[inline]
    fn emit_content(&mut self, s: String) {
        if !self.het && s.chars().any(|c| !c.is_whitespace()) {
            self.het = true;
        }
        self.push("content", s);
    }

    /// Consume `tag.len()` bytes from the front of the buffer.
    /// Safe because all tags are valid UTF-8 and always at char boundaries.
    #[inline]
    fn consume_tag(&mut self, tag: &str) {
        self.buf = self.buf[tag.len()..].to_string();
    }

    /// Pop and return the first character (by Unicode scalar) from the buffer.
    #[inline]
    fn pop_char(&mut self) -> String {
        let n = self.buf.chars().next().map(|c| c.len_utf8()).unwrap_or(0);
        if n == 0 {
            return String::new();
        }
        let ch = self.buf[..n].to_string();
        self.buf = self.buf[n..].to_string();
        ch
    }

    /// Take the first `size` bytes, which end at a char boundary, out of the buffer.
    #[inline]
    fn take(&mut self, size: usize) -> String {
        let rest = self.buf.split_off(size);
        std::mem::replace(&mut self.buf, rest)
    }

    #[inline]
    fn starts_with_any(&self, tags: &[&str]) -> bool {
        tags.iter().any(|t| self.buf.starts_with(t))
    }

    /// Return true if the current buffer could be the start (prefix) of any tag.
    /// Used to avoid emitting incomplete tag bytes as content.
    #[inline]
    fn could_be_partial(&self, tags: &[&str]) -> bool {
        let buf = self.buf.as_str();
        !buf.is_empty()
            && tags
                .iter()
                .any(|t| t.starts_with(buf) && buf.len() < t.len())
    }

    /// Flush the xml_tool_buffer as a raw tool call event for Python to resolve.
    fn flush_xml_tool(&mut self) {
        if !self.xtb.is_empty() {
            let xml = std::mem::take(&mut self.xtb);
            self.push("tool_call_raw_xml", xml);
        }
    }
}

// ── Helpers ───────────────────────────────────────────────────────────────────

/// Where the first of `signs` stands in `s`, or Mistral's mark. A bracket that ends the text may be
/// the beginning of that mark.
#[inline]
fn first_mark(s: &str, signs: &[char]) -> Option<usize> {
    let mistral = s.find(MISTRAL_OPENER).or_else(|| {
        (1..MISTRAL_OPENER.len())
            .rev()
            .find(|&size| s.ends_with(&MISTRAL_OPENER[..size]))
            .map(|size| s.len() - size)
    });
    [s.find(signs), mistral].into_iter().flatten().min()
}

// ── State handlers ────────────────────────────────────────────────────────────
// Each returns `true` to continue the outer loop, `false` to break.

fn handle_content(ctx: &mut Ctx) -> bool {
    if !ctx.het {
        // What opens the reply waits for the caller to say whether it is a call.
        let text = ctx.buf.trim_start();
        let opens = REPLY_OPENERS.iter().any(|t| text.starts_with(t));
        if opens || (!text.is_empty() && REPLY_OPENERS.iter().any(|t| t.starts_with(text))) {
            let space = ctx.buf.len() - text.len();
            if space > 0 {
                let s = ctx.take(space);
                ctx.emit_content(s);
            }
            if opens {
                ctx.state = ST_NATIVE;
            }
            return false;
        }
    }

    let signs: &[char] = if ctx.het { &['<', '`'] } else { &['<', '`', '{'] };
    match first_mark(&ctx.buf, signs) {
        None => {
            let s = std::mem::take(&mut ctx.buf);
            ctx.emit_content(s);
            false
        }
        Some(0) => handle_content_dispatch(ctx),
        Some(cutoff) => {
            // Emit plain text up to the first special char.
            let text = ctx.take(cutoff);
            ctx.emit_content(text);
            true
        }
    }
}

fn handle_content_dispatch(ctx: &mut Ctx) -> bool {
    // What a brace opens that opens the reply is read as a whole block by the caller, which knows
    // then whether it is a call or the reply itself. The buffer is left as it is, here as at the
    // marks of models' own calls.
    if !ctx.het && ctx.buf.starts_with('{') {
        ctx.state = ST_NAKED_JSON;
        return false;
    }
    if ctx.starts_with_any(NATIVE_OPENERS) {
        ctx.state = ST_NATIVE;
        return false;
    }

    for (tag, new_state) in CONTENT_TAG_TABLE {
        if ctx.buf.starts_with(tag) {
            ctx.state = *new_state;
            if ctx.state == ST_TOOL_CODE_XML {
                ctx.xtb = String::new();
            }
            ctx.consume_tag(tag);
            if ctx.state == ST_MD_JSON_BLOCK {
                // Markdown is display content, not a tool envelope.
                ctx.emit_content((*tag).to_string());
            }
            return true;
        }
    }

    // Check whether the buffer is a partial prefix of any known tag.
    // If so, wait for more data rather than emitting garbage.
    let tag_strs: Vec<&str> = CONTENT_TAG_TABLE.iter().map(|(t, _)| *t).collect();
    if ctx.could_be_partial(&tag_strs) || ctx.could_be_partial(NATIVE_OPENERS) {
        return false;
    }

    // Not a tag, not a partial — emit the first character and move on.
    let ch = ctx.pop_char();
    if !ch.is_empty() {
        ctx.emit_content(ch);
    }
    true
}

fn handle_think_plan_decision(ctx: &mut Ctx) -> bool {
    let (end_tag, ev_type): (&str, &'static str) = match ctx.state {
        ST_THINK => (TH_END, "reasoning"),
        ST_PLAN => (PLAN_END, "plan"),
        _ => (DEC_END, "decision"),
    };
    // A model may begin a call while it still thinks. Core's own <fc> stands in no thought.
    let openers: &[&str] = if ctx.state == ST_THINK { &NATIVE_OPENERS[1..] } else { &[] };
    let mark = if openers.is_empty() { ctx.buf.find('<') } else { first_mark(&ctx.buf, &['<']) };

    match mark {
        None => {
            let s = std::mem::take(&mut ctx.buf);
            ctx.push(ev_type, s);
            return false;
        }
        Some(0) => (),
        Some(cutoff) => {
            // Emit content up to the first mark.
            let s = ctx.take(cutoff);
            ctx.push(ev_type, s);
        }
    }

    if ctx.buf.starts_with(end_tag) {
        ctx.consume_tag(end_tag);
        ctx.state = ST_CONTENT;
        return true;
    }
    if ctx.starts_with_any(openers) {
        ctx.state = ST_NATIVE_IN_THINK;
        return false;
    }

    // Partial tag in buffer — wait.
    if ctx.could_be_partial(&[end_tag]) || ctx.could_be_partial(openers) {
        return false;
    }

    // Not a match, not partial — emit one character.
    let ch = ctx.pop_char();
    if !ch.is_empty() {
        ctx.push(ev_type, ch);
    }
    true
}

fn handle_md_json_block(ctx: &mut Ctx) -> bool {
    // Preserve both fences and the payload. Keep at most two trailing
    // backticks if the closing delimiter spans provider deltas.
    if let Some(pos) = ctx.buf.find(MD_END) {
        let end = pos + MD_END.len();
        let text = ctx.buf[..end].to_string();
        ctx.buf = ctx.buf[end..].to_string();
        ctx.emit_content(text);
        ctx.state = ST_CONTENT;
        return true;
    }

    let keep = (1..MD_END.len())
        .rev()
        .find(|&size| ctx.buf.ends_with(&MD_END[..size]))
        .unwrap_or(0);
    let cutoff = ctx.buf.len() - keep;
    if cutoff > 0 {
        let text = ctx.buf[..cutoff].to_string();
        ctx.buf = ctx.buf[cutoff..].to_string();
        ctx.emit_content(text);
    }
    false
}

fn handle_xml_tool(ctx: &mut Ctx) -> bool {
    let end_tag: &str = match ctx.state {
        ST_FC => FC_END,
        ST_TOOL_CALL_XML => TC_END,
        ST_TOOL_CODE_XML => TCODE_END,
        _ => unreachable!("non-tool state in handle_xml_tool"),
    };

    if ctx.buf.starts_with(end_tag) {
        ctx.consume_tag(end_tag);
        ctx.state = ST_CONTENT;
        ctx.flush_xml_tool();
        return true;
    }

    // Partial end-tag — wait.
    if end_tag.starts_with(ctx.buf.as_str()) && ctx.buf.len() < end_tag.len() {
        return false;
    }

    // Scan to the first character that COULD be the start of the end-tag,
    // then emit everything before it into the tool buffer.
    let first_end_char = end_tag.chars().next().unwrap();
    match ctx.buf.find(first_end_char) {
        None => {
            let s = std::mem::take(&mut ctx.buf);
            ctx.xtb.push_str(&s);
            ctx.push("call_arguments", s);
            false
        }
        Some(0) => {
            let ch = ctx.pop_char();
            ctx.xtb.push_str(&ch);
            ctx.push("call_arguments", ch);
            true
        }
        Some(i) => {
            let s = ctx.buf[..i].to_string();
            ctx.buf = ctx.buf[i..].to_string();
            ctx.xtb.push_str(&s);
            ctx.push("call_arguments", s);
            true
        }
    }
}

// ── Main dispatch loop ────────────────────────────────────────────────────────

fn process(ctx: &mut Ctx) {
    loop {
        if ctx.buf.is_empty() {
            break;
        }

        let cont = match ctx.state {
            ST_CONTENT => handle_content(ctx),
            ST_THINK | ST_PLAN | ST_DECISION => handle_think_plan_decision(ctx),
            ST_FC | ST_TOOL_CALL_XML | ST_TOOL_CODE_XML => handle_xml_tool(ctx),
            ST_MD_JSON_BLOCK => handle_md_json_block(ctx),
            // the caller reads these
            ST_NAKED_JSON | ST_NATIVE | ST_NATIVE_IN_THINK => false,
            _ => {
                // Unknown state: flush as content and stop.
                let s = std::mem::take(&mut ctx.buf);
                ctx.emit_content(s);
                false
            }
        };

        if !cont {
            break;
        }
    }
}

// ── PyO3 bindings ─────────────────────────────────────────────────────────────

/// Drop-in replacement for the C extension `process_buffer` function.
///
/// Signature is identical to `delta_normalizer_core.process_buffer` so the
/// Python wrapper (`delta_normalizer.py`) requires minimal changes.
#[pyfunction]
fn process_buffer(
    py: Python<'_>,
    buffer: String,
    state: u8,
    json_depth: i32,
    has_emitted_text: i32,
    xml_tool_buffer: String,
    run_id: String,
) -> PyResult<(PyObject, String, u8, i32, i32, String)> {
    let mut ctx = Ctx {
        buf: buffer,
        state,
        json_depth,
        het: has_emitted_text != 0,
        xtb: xml_tool_buffer,
        run_id,
        events: Vec::new(),
    };

    process(&mut ctx);

    let py_list = PyList::empty(py);
    for ev in &ctx.events {
        let d = PyDict::new(py);
        d.set_item("type", ev.ev_type)?;
        d.set_item("content", &ev.content)?;
        d.set_item("run_id", &ev.run_id)?;
        py_list.append(d)?;
    }

    Ok((
        py_list.into(),
        ctx.buf,
        ctx.state,
        ctx.json_depth,
        ctx.het as i32,
        ctx.xtb,
    ))
}

// Dedicated raw Ergo scanner. Keep legacy process_buffer's ABI and grammar
// unchanged; raw Ergo must be selected explicitly by its caller.
const ERGO_CONTENT: u8 = 0;
const ERGO_REASONING: u8 = 1;
const ERGO_TOOL: u8 = 2;
const ERGO_DONE: u8 = 3;
const ERGO_TAGS: [&str; 6] = [
    "<ctrl0>", "<ctrl1>", "<ctrl2>", "<ctrl3>", "<ctrl4>", "<ctrl100>",
];

type ErgoBuffer = (Vec<(&'static str, String)>, String, u8, u8, String);

#[pyfunction]
fn process_ergo_buffer(
    buffer: String,
    mut state: u8,
    mut quote: u8,
    mut tool: String,
) -> PyResult<ErgoBuffer> {
    use pyo3::exceptions::PyValueError;
    let mut events = Vec::new();
    let mut pos = 0;
    while pos < buffer.len() {
        let tail = &buffer[pos..];
        if state == ERGO_DONE {
            if !tail.bytes().all(|c| matches!(c, b' ' | b'\t' | b'\r' | b'\n')) {
                return Err(PyValueError::new_err("Ergo data after end of turn"));
            }
            pos = buffer.len();
            break;
        }
        let ch = tail.chars().next().unwrap();
        if state == ERGO_TOOL && quote != 0 {
            tool.push(ch);
            pos += ch.len_utf8();
            if quote == 2 {
                quote = 1;
            } else if ch == '\\' {
                quote = 2;
            } else if ch == '"' {
                quote = 0;
            }
            continue;
        }
        if ch == '<' {
            if let Some(tag) = ERGO_TAGS.iter().copied().find(|t| tail.starts_with(*t)) {
                pos += tag.len();
                if state == ERGO_TOOL {
                    if tag != "<ctrl4>" {
                        return Err(PyValueError::new_err("Unexpected Ergo control in tool call"));
                    }
                    events.push(("tool_call_raw_ergo", std::mem::take(&mut tool)));
                    state = ERGO_CONTENT;
                } else {
                    match tag {
                        "<ctrl0>" => (),
                        "<ctrl1>" => state = ERGO_REASONING,
                        "<ctrl2>" => state = ERGO_CONTENT,
                        "<ctrl3>" if state == ERGO_CONTENT => state = ERGO_TOOL,
                        "<ctrl100>" if state == ERGO_CONTENT => state = ERGO_DONE,
                        _ => return Err(PyValueError::new_err("Unexpected Ergo control token")),
                    }
                }
                continue;
            }
            if ERGO_TAGS.iter().any(|t| t.starts_with(tail)) {
                break;
            }
        }
        if state == ERGO_TOOL {
            tool.push(ch);
            pos += ch.len_utf8();
            if ch == '"' {
                quote = 1;
            }
        } else {
            let next = pos + ch.len_utf8();
            let end = buffer[next..].find('<').map_or(buffer.len(), |i| next + i);
            let kind = if state == ERGO_REASONING { "reasoning" } else { "content" };
            events.push((kind, buffer[pos..end].to_string()));
            pos = end;
        }
    }
    Ok((events, buffer[pos..].to_string(), state, quote, tool))
}

#[pymodule]
fn delta_normalizer_rs(_py: Python<'_>, m: &PyModule) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(process_buffer, m)?)?;
    m.add_function(wrap_pyfunction!(process_ergo_buffer, m)?)?;

    // Export state constants — same values as C extension for drop-in compat.
    m.add("ST_CONTENT", ST_CONTENT)?;
    m.add("ST_THINK", ST_THINK)?;
    m.add("ST_PLAN", ST_PLAN)?;
    m.add("ST_DECISION", ST_DECISION)?;
    m.add("ST_FC", ST_FC)?;
    m.add("ST_TOOL_CALL_XML", ST_TOOL_CALL_XML)?;
    m.add("ST_TOOL_CODE_XML", ST_TOOL_CODE_XML)?;
    m.add("ST_MD_JSON_BLOCK", ST_MD_JSON_BLOCK)?;
    m.add("ST_NAKED_JSON", ST_NAKED_JSON)?;
    m.add("ST_NATIVE", ST_NATIVE)?;
    m.add("ST_NATIVE_IN_THINK", ST_NATIVE_IN_THINK)?;

    Ok(())
}
