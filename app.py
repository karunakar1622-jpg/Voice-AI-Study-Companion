import hashlib
import html
import json
import math
import os
import re
import time
import uuid

import streamlit as st
from google import genai
from google.genai import types
from pypdf import PdfReader

GEMINI_MODEL = "gemini-3.5-flash-lite"
VOICE_TAB_LABELS = {
    "topics": "📖 Study Chunk",
    "pomodoro": "📖 Study Chunk",
    "infographic": "🗺️ Visual Infographic",
    "flashcards": "🃏 Flashcards",
    "feynman": "🎤 Teach It Back",
    "quiz": "📝 Quiz",
    "tutor": "🤖 AI Tutor",
    "progress": "📊 Progress",
}

st.set_page_config(
    page_title="Voice AI Study Engine",
    page_icon="🎓",
    layout="wide",
    initial_sidebar_state="expanded",
)

st.markdown(
    """
<style>
    .main-header {
        font-size: 2.1rem;
        font-weight: 700;
        color: #1E3A8A;
        margin-bottom: 0.2rem;
    }
    .sub-header {
        font-size: 1.05rem;
        color: #475569;
        margin-bottom: 1.5rem;
    }
    .chunk-box {
        background-color: #F8FAFC;
        border-left: 4px solid #2563EB;
        padding: 1rem;
        border-radius: 8px;
        margin-bottom: 1rem;
        color: #1E293B;
    }
</style>
""",
    unsafe_allow_html=True,
)

VOICE_LANGUAGES = {
    "English (India)": "en-IN",
    "English (US)": "en-US",
    "Hindi": "hi-IN",
    "Telugu": "te-IN",
}

VOICE_COMPONENT = st.components.v2.component(
    "voice_study_engine.continuous_voice",
    html="""
<div class="voice-control">
  <div class="voice-buttons">
    <button id="voice-start" type="button">Start listening</button>
    <button id="voice-stop" type="button">Stop listening</button>
    <button id="voice-interrupt" type="button">Interrupt speech</button>
  </div>
  <p id="voice-status" role="status" aria-live="polite">Voice is ready.</p>
  <p id="voice-interim" aria-live="polite"></p>
</div>
""",
    css="""
.voice-control { color: var(--st-text-color); font-family: var(--st-font); }
.voice-buttons { display: flex; flex-wrap: wrap; gap: .5rem; }
.voice-buttons button {
  border: 1px solid var(--st-border-color);
  border-radius: var(--st-button-radius);
  background: var(--st-secondary-background-color);
  color: var(--st-text-color);
  padding: .5rem .8rem;
  cursor: pointer;
}
.voice-buttons button:first-child {
  background: var(--st-primary-color);
  color: var(--st-background-color);
}
#voice-status { margin: .6rem 0 0; }
#voice-interim { min-height: 1.2em; opacity: .75; margin: .2rem 0 0; }
""",
    js="""
const instances = new WeakMap()

export default function (component) {
  const { data, parentElement, setStateValue, setTriggerValue } = component
  let state = instances.get(parentElement)

  if (!state) {
    const startButton = parentElement.querySelector("#voice-start")
    const stopButton = parentElement.querySelector("#voice-stop")
    const interruptButton = parentElement.querySelector("#voice-interrupt")
    const status = parentElement.querySelector("#voice-status")
    const interim = parentElement.querySelector("#voice-interim")
    const Recognition = window.SpeechRecognition || window.webkitSpeechRecognition

    state = {
      recognition: Recognition ? new Recognition() : null,
      shouldListen: false,
      recognitionStarting: false,
      recognitionActive: false,
      lastSpeechText: "",
      speechOffset: 0,
      playbackId: 0,
      responseId: data.response_id || 0,
      controlId: data.control_id || 0,
      transcript: "",
      confidenceTotal: 0,
      confidenceCount: 0,
      turnTimer: null,
      restartTimer: null,
    }
    instances.set(parentElement, state)

    state.language = data.language || "en-IN"
    const setStatus = (message) => { status.textContent = message }
    const reportBrowserError = (message) => {
      setStatus(message)
      state.setTriggerValue("browser_error", message)
    }
    const startRecognition = () => {
      if (
        !state.recognition ||
        !state.shouldListen ||
        state.recognitionStarting ||
        state.recognitionActive
      ) return
      state.recognitionStarting = true
      try {
        state.recognition.start()
      } catch (error) {
        state.recognitionStarting = false
        if (error.name === "InvalidStateError") {
          state.recognitionActive = true
          setStatus("Listening...")
        } else {
          state.shouldListen = false
          state.setStateValue("listening", false)
          reportBrowserError(`Microphone error: ${error.message}`)
        }
      }
    }
    const stopSpeaking = () => {
      state.playbackId += 1
      window.__voiceStudySpeechId = (window.__voiceStudySpeechId || 0) + 1
      if (window.speechSynthesis) window.speechSynthesis.cancel()
    }
    const speakText = (text, offset = 0) => {
      if (!window.speechSynthesis || !window.SpeechSynthesisUtterance) {
        reportBrowserError("Spoken responses are not supported in this browser.")
        return
      }
      const cleanText = String(text)
        .replace(/[*#_$`]/g, "")
        .replace(/\\\\rightarrow/g, "leads to")
        .replace(/\\s+/g, " ")
        .trim()
      const playbackId = (window.__voiceStudySpeechId || 0) + 1
      window.__voiceStudySpeechId = playbackId
      state.playbackId = playbackId
      window.speechSynthesis.cancel()
      state.lastSpeechText = cleanText
      state.speechOffset = offset
      const chunks = []
      let chunkStart = offset
      while (chunkStart < cleanText.length) {
        let chunkEnd = Math.min(chunkStart + 220, cleanText.length)
        if (chunkEnd < cleanText.length) {
          const wordBoundary = cleanText.lastIndexOf(" ", chunkEnd)
          if (wordBoundary > chunkStart) chunkEnd = wordBoundary + 1
        }
        chunks.push({ text: cleanText.slice(chunkStart, chunkEnd), start: chunkStart })
        chunkStart = chunkEnd
      }
      const speakNextChunk = () => {
        if (
          playbackId !== state.playbackId ||
          playbackId !== window.__voiceStudySpeechId
        ) return
        const chunk = chunks.shift()
        if (!chunk) {
          state.speechOffset = 0
          return
        }
        const utterance = new SpeechSynthesisUtterance(chunk.text)
        utterance.lang = state.language
        utterance.rate = 0.98
        utterance.onboundary = (event) => {
          if (event.name === "word") {
            state.speechOffset = chunk.start + event.charIndex
          }
        }
        utterance.onend = () => {
          state.speechOffset = chunk.start + chunk.text.length
          speakNextChunk()
        }
        utterance.onerror = (event) => {
          if (
            playbackId !== state.playbackId ||
            playbackId !== window.__voiceStudySpeechId
          ) return
          if (event.error === "canceled" || event.error === "interrupted") return
          stopSpeaking()
          reportBrowserError(`Speech playback error: ${event.error}.`)
        }
        try {
          window.speechSynthesis.speak(utterance)
        } catch (error) {
          stopSpeaking()
          reportBrowserError(`Speech playback failed: ${error.message}`)
        }
      }
      speakNextChunk()
    }
    state.speakText = speakText
    state.stopSpeaking = stopSpeaking
    const discardPendingTranscript = () => {
      window.clearTimeout(state.turnTimer)
      state.transcript = ""
      state.confidenceTotal = 0
      state.confidenceCount = 0
      interim.textContent = ""
    }
    const emitTranscript = () => {
      if (!state.shouldListen) return
      const transcript = state.transcript.trim()
      if (!transcript) return
      const confidence = state.confidenceCount
        ? state.confidenceTotal / state.confidenceCount
        : 0
      state.setTriggerValue("speech", {
        id: `${Date.now()}-${Math.random().toString(36).slice(2)}`,
        transcript,
        confidence,
      })
      state.transcript = ""
      state.confidenceTotal = 0
      state.confidenceCount = 0
      interim.textContent = ""
      setStatus(state.shouldListen ? "Listening for your next turn..." : "Speech received.")
    }

    if (state.recognition) {
      state.recognition.continuous = true
      state.recognition.interimResults = true
      state.recognition.maxAlternatives = 1
      state.recognition.onstart = () => {
        state.recognitionStarting = false
        state.recognitionActive = true
        if (!state.shouldListen) {
          state.setStateValue("listening", false)
          state.recognition.stop()
          setStatus("Listening is off.")
          return
        }
        state.setStateValue("listening", true)
        setStatus("Listening...")
        state.setTriggerValue("browser_error", "")
      }
      state.recognition.onresult = (event) => {
        if (!state.shouldListen) return
        let interimText = ""
        for (let index = event.resultIndex; index < event.results.length; index += 1) {
          const result = event.results[index]
          const text = result[0].transcript.trim()
          if (result.isFinal && text) {
            state.transcript += `${text} `
            const confidence = Number(result[0].confidence)
            if (Number.isFinite(confidence) && confidence > 0) {
              state.confidenceTotal += confidence
              state.confidenceCount += 1
            }
          } else {
            interimText += `${text} `
          }
        }
        interim.textContent = interimText.trim()
        if (state.transcript.trim()) {
          window.clearTimeout(state.turnTimer)
          state.turnTimer = window.setTimeout(emitTranscript, 1000)
        }
      }
      state.recognition.onerror = (event) => {
        if (event.error === "no-speech" || event.error === "aborted") return
        state.shouldListen = false
        state.setStateValue("listening", false)
        const message = event.error === "not-allowed" || event.error === "service-not-allowed"
          ? "Microphone permission was denied. Allow microphone access and use HTTPS or localhost."
          : event.error === "network"
            ? "Speech recognition needs an internet connection. Check your connection or use the recording fallback."
            : `Speech recognition error: ${event.error}`
        discardPendingTranscript()
        reportBrowserError(message)
      }
      state.recognition.onend = () => {
        state.recognitionStarting = false
        state.recognitionActive = false
        if (state.shouldListen) {
          window.clearTimeout(state.restartTimer)
          state.restartTimer = window.setTimeout(startRecognition, 250)
        } else {
          setStatus("Listening is off.")
        }
      }
    } else {
      setStatus("Continuous speech recognition is not supported in this browser. Use the recording fallback below.")
      startButton.disabled = true
    }

    startButton.onclick = () => {
      if (!state.recognition) return
      if (state.shouldListen) {
        setStatus(state.recognitionActive ? "Listening..." : "Starting listening...")
        return
      }
      if (!window.isSecureContext && location.hostname !== "localhost") {
        reportBrowserError("Microphone access requires HTTPS or localhost.")
        return
      }
      discardPendingTranscript()
      state.shouldListen = true
      state.setStateValue("listening", true)
      setStatus("Starting listening...")
      startRecognition()
    }
    stopButton.onclick = () => {
      state.shouldListen = false
      state.setStateValue("listening", false)
      window.clearTimeout(state.restartTimer)
      discardPendingTranscript()
      if (state.recognition && (state.recognitionActive || state.recognitionStarting)) {
        setStatus("Stopping listening...")
        try {
          state.recognition.stop()
        } catch (error) {
          if (error.name === "InvalidStateError") {
            state.recognitionActive = false
            state.recognitionStarting = false
            setStatus("Listening is off.")
          } else {
            reportBrowserError(`Microphone error: ${error.message}`)
          }
        }
      } else {
        setStatus("Listening is off.")
      }
    }
    interruptButton.onclick = () => {
      stopSpeaking()
      setStatus(state.shouldListen ? "Speech stopped. Listening..." : "Speech stopped.")
    }
  }

  state.setStateValue = setStateValue
  state.setTriggerValue = setTriggerValue
  state.language = data.language || "en-IN"
  if (state.recognition && data.language) state.recognition.lang = data.language

  if (data.control_id > state.controlId) {
    state.controlId = data.control_id
    if (data.control === "stop") state.stopSpeaking()
    if (data.control === "pause" && window.speechSynthesis) window.speechSynthesis.pause()
    if (data.control === "resume") {
      if (window.speechSynthesis && window.speechSynthesis.paused) {
        window.speechSynthesis.resume()
      } else if (state.lastSpeechText) {
        state.speakText(state.lastSpeechText, state.speechOffset)
      }
    }
  }

  if (data.response_id > state.responseId) {
    state.responseId = data.response_id
    if (data.speak && data.response_text) state.speakText(data.response_text)
  }

  return () => {
    window.clearTimeout(state.turnTimer)
    window.clearTimeout(state.restartTimer)
    if (state.recognition) {
      state.shouldListen = false
      state.recognition.stop()
    }
    if (window.speechSynthesis) window.speechSynthesis.cancel()
    instances.delete(parentElement)
  }
}
""",
)


class GeminiAPIError(RuntimeError):
    pass


def initialize_state():
    defaults = {
        "chunks": [],
        "source_text": "",
        "doc_title": "No study material loaded",
        "current_chunk_idx": 0,
        "focus_minutes": 25,
        "break_minutes": 5,
        "timer_session": "Focus",
        "timer_seconds": 25 * 60,
        "timer_running": False,
        "timer_paused": False,
        "timer_deadline": None,
        "timer_completion_count": 0,
        "quiz_answer_count": 0,
        "flashcard_answer_count": 0,
        "timer_notice": "",
        "timer_notice_id": 0,
        "timer_notified_id": 0,
        "infographic_text": "",
        "flashcards": [],
        "flashcard_index": 0,
        "flashcard_score": 0,
        "quiz_questions": [],
        "quiz_index": 0,
        "quiz_score": 0,
        "quiz_answered": False,
        "weak_topics": [],
        "completed_topics": [],
        "feynman_feedback": "",
        "spoken_transcript": "",
        "teach_audio_hash": "",
        "voice_audio_version": 0,
        "last_voice_audio_hash": "",
        "pending_voice_text": "",
        "voice_mode": "topics",
        "voice_reply": "",
        "voice_reply_id": 0,
        "voice_reply_speak": True,
        "voice_spoken_id": 0,
        "voice_error": "",
        "voice_language": "en-IN",
        "last_voice_transcript": "",
        "speech_control": "",
        "speech_control_id": 0,
        "speech_control_done_id": 0,
        "processed_browser_voice_event_ids": [],
        "tutor_history": [],
        "handled_tutor_request_ids": [],
        "tutor_prompt": "",
        "pending_tutor_question": "",
        "tutor_submission_id": 0,
        "quiz_manual_answer": "",
        "flashcard_manual_answer": "",
        "flashcard_revealed": False,
        "flashcard_feedback": "",
        "pending_voice_request_id": "",
    }
    for key, value in defaults.items():
        if key not in st.session_state:
            st.session_state[key] = value


initialize_state()
st.session_state.pop("user_api_key", None)


def set_voice_mode(mode):
    st.session_state.voice_mode = mode
    st.session_state["main_tabs"] = VOICE_TAB_LABELS[mode]


def get_api_key():
    return os.getenv("GEMINI_API_KEY", "")


def require_api_key():
    api_key = get_api_key()
    if not api_key:
        raise GeminiAPIError("Gemini AI is not configured on the backend. Set GEMINI_API_KEY.")
    return api_key


def call_gemini(prompt_text, audio_bytes=None, mime_type="audio/wav", json_output=False):
    api_key = require_api_key()
    contents = prompt_text
    if audio_bytes is not None:
        contents = [
            prompt_text,
            types.Part.from_bytes(data=audio_bytes, mime_type=mime_type),
        ]
    config = types.GenerateContentConfig(response_mime_type="application/json") if json_output else None
    try:
        client = genai.Client(api_key=api_key)
        response = client.models.generate_content(
            model=GEMINI_MODEL,
            contents=contents,
            config=config,
        )
    except Exception:
        raise GeminiAPIError(
            "Gemini request failed. Check the backend configuration and try again."
        ) from None
    if not response.text or not response.text.strip():
        raise GeminiAPIError("Gemini returned an empty response. Please retry.")
    return response.text.strip()


def parse_json_response(response_text):
    cleaned = response_text.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", cleaned, flags=re.IGNORECASE)
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError as error:
        raise GeminiAPIError("Gemini returned an invalid structured response. Please retry.") from error


def split_words_into_chunks(words, words_per_chunk=220):
    return [
        f"Chunk {index // words_per_chunk + 1}:\n"
        + " ".join(words[index:index + words_per_chunk])
        for index in range(0, len(words), words_per_chunk)
    ]


def extract_pdf_chunks(uploaded_file, words_per_chunk=220):
    uploaded_file.seek(0)
    reader = PdfReader(uploaded_file)
    page_text = [page.extract_text() or "" for page in reader.pages]
    source_text = "\n\n".join(text.strip() for text in page_text if text.strip())
    if not source_text:
        raise ValueError("This PDF has no extractable text. Try a text-based PDF or paste the chapter.")
    chunks = split_words_into_chunks(source_text.split(), words_per_chunk)
    if not chunks:
        raise ValueError("No readable study content was found in the PDF.")
    return chunks, source_text


def get_current_chunk():
    chunks = st.session_state.chunks
    if not chunks:
        return ""
    index = min(max(st.session_state.current_chunk_idx, 0), len(chunks) - 1)
    st.session_state.current_chunk_idx = index
    return chunks[index]


def speak_out_loud(text_to_read, button_label="🔊 Listen"):
    clean_text = (
        str(text_to_read)
        .replace("*", "")
        .replace("#", "")
        .replace("$", "")
        .replace("\\rightarrow", "leads to")
        .replace("\n", " ")
        .strip()
    )
    safe_js_text = json.dumps(clean_text).replace("<", "\\u003c")
    speak_id = f"voice-speak-{uuid.uuid4().hex}"
    stop_id = f"voice-stop-{uuid.uuid4().hex}"
    html_code = f"""
    <div style="display:flex; gap:8px; align-items:center; margin:4px 0 8px;">
        <button id="{speak_id}" style="background:#2563EB;color:white;border:0;padding:8px 14px;
        border-radius:6px;cursor:pointer;font-weight:600;">{html.escape(button_label)}</button>
        <button id="{stop_id}" style="background:#E2E8F0;color:#1E293B;border:0;padding:8px 12px;
            border-radius:6px;cursor:pointer;">⏹️ Stop</button>
    </div>
    <script>
        (() => {{
            const text = {safe_js_text};
            const speakButton = document.getElementById("{speak_id}");
            const stopButton = document.getElementById("{stop_id}");
            speakButton.onclick = () => {{
                const speechId = (window.__voiceStudySpeechId || 0) + 1;
                window.__voiceStudySpeechId = speechId;
                window.speechSynthesis.cancel();
                const chunks = [];
                let chunk = "";
                for (const word of text.match(/\\S+\\s*/g) || []) {{
                    if (chunk && chunk.length + word.length > 220) {{
                        chunks.push(chunk);
                        chunk = "";
                    }}
                    chunk += word;
                }}
                if (chunk) chunks.push(chunk);
                const speakNextChunk = () => {{
                if (window.__voiceStudySpeechId !== speechId) return;
                    const nextChunk = chunks.shift();
                    if (!nextChunk) return;
                    const message = new SpeechSynthesisUtterance(nextChunk);
                    message.rate = 0.98;
                     message.onend = speakNextChunk;
                    message.onerror = (event) => {{
                        if (window.__voiceStudySpeechId !== speechId
                            || event.error === "canceled" || event.error === "interrupted") return;
                        speakNextChunk();
                    }};
                    window.speechSynthesis.speak(message);
                }};
                speakNextChunk();
            }};
            stopButton.onclick = () => {{
                window.__voiceStudySpeechId = (window.__voiceStudySpeechId || 0) + 1;
                window.speechSynthesis.cancel();
            }};
        }})();
    </script>
    """
    st.html(html_code, unsafe_allow_javascript=True)


def control_speech(action):
    scripts = {
        "stop": "window.speechSynthesis.cancel();",
        "pause": "window.speechSynthesis.pause();",
        "resume": "window.speechSynthesis.resume();",
    }
    st.html(f"<script>{scripts[action]}</script>", unsafe_allow_javascript=True)


def set_voice_reply(text, speak=True):
    st.session_state.voice_reply = text
    st.session_state.voice_reply_id += 1
    st.session_state.voice_reply_speak = speak


def reset_study_voice_context():
    st.session_state.tutor_history = []
    st.session_state.pending_voice_text = ""
    st.session_state.last_voice_transcript = ""
    st.session_state.voice_reply = ""
    st.session_state.voice_reply_id += 1
    st.session_state.voice_reply_speak = False
    st.session_state.voice_audio_version += 1
    st.session_state.last_voice_audio_hash = ""
    st.session_state.speech_control = "stop"
    st.session_state.speech_control_id += 1


def normalize_command(text):
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s'-]", " ", text.lower()).strip())


def source_required():
    if not st.session_state.source_text:
        set_voice_reply("Upload a PDF or paste chapter text first so I can use your study material.")
        return False
    return True


def add_weak_topic(topic):
    if topic and topic not in st.session_state.weak_topics:
        st.session_state.weak_topics.append(topic)


def generate_flashcards():
    if not source_required():
        return
    response = call_gemini(
        "Create exactly 5 useful study flashcards from the study text. "
        'Return a JSON array with objects containing "q" and "a" string fields.\n\n'
        + get_current_chunk(),
        json_output=True,
    )
    cards = parse_json_response(response)
    if not isinstance(cards, list) or not cards or not all(
        isinstance(card, dict) and isinstance(card.get("q"), str) and isinstance(card.get("a"), str)
        for card in cards
    ):
        raise GeminiAPIError("Gemini returned flashcards in an unexpected format.")
    st.session_state.flashcards = cards
    st.session_state.flashcard_index = 0
    st.session_state.flashcard_score = 0
    st.session_state.flashcard_answer_count = 0
    st.session_state.flashcard_revealed = False
    st.session_state.flashcard_feedback = ""


def move_flashcard(offset):
    cards = st.session_state.flashcards
    if not cards:
        return
    st.session_state.flashcard_index = (
        st.session_state.flashcard_index + offset
    ) % len(cards)
    st.session_state.flashcard_revealed = False
    st.session_state.flashcard_feedback = ""


def generate_quiz():
    if not source_required():
        return
    response = call_gemini(
        "Create 5 multiple-choice questions using only the supplied study text. "
        'Return a JSON array of objects with "question", "options" (array of 4 strings), '
        '"answer" (the exact correct option), "explanation", and "topic" string fields.\n\n'
        + st.session_state.source_text,
        json_output=True,
    )
    questions = parse_json_response(response)
    if not isinstance(questions, list) or not questions or not all(
        isinstance(item, dict)
        and isinstance(item.get("question"), str)
        and isinstance(item.get("options"), list)
        and isinstance(item.get("answer"), str)
        and isinstance(item.get("explanation"), str)
        for item in questions
    ):
        raise GeminiAPIError("Gemini returned quiz questions in an unexpected format.")
    st.session_state.quiz_questions = questions
    st.session_state.quiz_index = 0
    st.session_state.quiz_score = 0
    st.session_state.quiz_answer_count = 0
    st.session_state.quiz_answered = False


def evaluate_answer(question, answer, topic=""):
    response = call_gemini(
        "Evaluate the student's answer against the reference answer. "
        "Be fair to equivalent wording. Return JSON with boolean field "
        '"correct" and string field "feedback".\n\n'
        f"Topic: {topic}\nQuestion: {question.get('question', question.get('q', ''))}\n"
        f"Reference answer: {question.get('answer', question.get('a', ''))}\n"
        f"Student answer: {answer}",
        json_output=True,
    )
    result = parse_json_response(response)
    if not isinstance(result, dict) or not isinstance(result.get("correct"), bool) or not isinstance(
        result.get("feedback"), str
    ):
        raise GeminiAPIError("Gemini returned an unexpected answer evaluation.")
    return result


def analyze_feynman_explanation(explanation):
    chunk = get_current_chunk()
    response = call_gemini(
        f"Compare the student's explanation with the source material. Preferred language: "
        f"{st.session_state.language_pref}. Identify accurate points, misconceptions, and "
        "important missing concepts. Give brief constructive feedback and a corrected explanation.\n\n"
        f"Source material:\n{chunk}\n\nStudent explanation:\n{explanation}"
    )
    st.session_state.feynman_feedback = response
    st.session_state.spoken_transcript = explanation
    st.session_state.tutor_history.extend(
        [("user", f"Teach it back: {explanation}"), ("assistant", response)]
    )
    st.session_state.tutor_history = st.session_state.tutor_history[-24:]
    st.session_state.completed_topics.append(f"Chunk {st.session_state.current_chunk_idx + 1}")
    return response


def transcribe_voice_with_gemini(audio_bytes, mime_type="audio/wav"):
    return call_gemini(
        "Transcribe the student's speech accurately and return only the words spoken. "
        "The student may speak English, Telugu, Hindi, or mixed Tenglish/Hinglish. "
        "Do not answer the speech or add commentary.",
        audio_bytes=audio_bytes,
        mime_type=mime_type,
    )


def ask_ai_tutor(question, request_id=None):
    if not source_required():
        return
    if request_id:
        handled_ids = st.session_state.handled_tutor_request_ids
        if request_id in handled_ids:
            return
        handled_ids.append(request_id)
        st.session_state.handled_tutor_request_ids = handled_ids[-100:]
    history = st.session_state.tutor_history[-12:]
    conversation = "\n".join(
        f"{'Student' if role == 'user' else 'Tutor'}: {message}" for role, message in history
    )
    response = call_gemini(
        f"You are an encouraging study tutor. Answer using the uploaded study material below. "
        f"If the material does not contain the answer, say so rather than inventing facts. "
        f"Preferred language: {st.session_state.language_pref}. Keep spoken answers concise. "
        f"Focus on the current topic when relevant:\n{get_current_chunk()}\n\n"
        f"Uploaded study material:\n{st.session_state.source_text}\n\n"
        f"Recent conversation:\n{conversation}\n\nStudent: {question}"
    )
    st.session_state.tutor_history.extend([("user", question), ("assistant", response)])
    st.session_state.tutor_history = st.session_state.tutor_history[-24:]
    set_voice_reply(response)


def queue_tutor_submission():
    question = st.session_state.tutor_prompt.strip()
    if not question:
        return
    st.session_state.pending_tutor_question = question
    st.session_state.tutor_submission_id += 1
    st.session_state.tutor_prompt = ""


def evaluate_quiz_answer(answer):
    question = st.session_state.quiz_questions[st.session_state.quiz_index]
    result = evaluate_answer(question, answer, question.get("topic", ""))
    st.session_state.quiz_answer_count += 1
    if result["correct"]:
        st.session_state.quiz_score += 1
    else:
        add_weak_topic(question.get("topic") or question["question"])
    st.session_state.quiz_answered = True
    set_voice_reply(result["feedback"] + " " + question.get("explanation", ""))


def evaluate_flashcard_answer(answer):
    card = st.session_state.flashcards[st.session_state.flashcard_index]
    result = evaluate_answer(card, answer)
    st.session_state.flashcard_answer_count += 1
    if result["correct"]:
        st.session_state.flashcard_score += 1
    else:
        add_weak_topic(card["q"])
    st.session_state.flashcard_feedback = result["feedback"]
    set_voice_reply(result["feedback"])


def generate_infographic():
    if not source_required():
        return
    st.session_state.infographic_text = call_gemini(
        "Create a concise Markdown visual concept map from the uploaded study material. "
        "Use headings, numbered steps, arrows, and accurate relationships. Return only Markdown.\n\n"
        + st.session_state.source_text
    )
    set_voice_reply("The infographic has been generated from your uploaded study material.")


def render_topic(index=None):
    chunks = st.session_state.chunks
    if not chunks:
        source_required()
        return
    set_voice_mode("topics")
    if index is not None:
        st.session_state.current_chunk_idx = max(0, min(index, len(chunks) - 1))
    chunk = get_current_chunk()
    set_voice_reply(chunk)


def process_voice_request(text, request_id=None):
    command = normalize_command(text)

    def ask_tutor(question):
        ask_ai_tutor(question, request_id=request_id)

    if not command:
        set_voice_reply("I didn't hear any words. Please retry.")
        return

    if command in {"help", "what can i say", "voice help"}:
        set_voice_reply(
            "Try: explain this topic, next or previous topic, repeat that, explain more simply, "
            "give me an example, start quiz or flashcards, start Pomodoro, pause, resume or reset "
            "the timer, stop speaking, continue, show my progress, or ask a question."
        )
        return
    if "stop speaking" in command or command in {"stop", "be quiet"}:
        st.session_state.speech_control = "stop"
        st.session_state.speech_control_id += 1
        set_voice_reply("Speaking stopped.", speak=False)
        return
    if command in {"pause timer", "pause pomodoro"}:
        set_voice_mode("pomodoro")
        if st.session_state.timer_running and st.session_state.timer_deadline is not None:
            st.session_state.timer_seconds = max(
                0, math.ceil(st.session_state.timer_deadline - time.time())
            )
        st.session_state.timer_running = False
        st.session_state.timer_paused = True
        st.session_state.timer_deadline = None
        set_voice_reply("Pomodoro paused.")
        return
    if command in {"resume timer", "resume pomodoro"}:
        set_voice_mode("pomodoro")
        st.session_state.timer_running = True
        st.session_state.timer_paused = False
        st.session_state.timer_deadline = time.time() + st.session_state.timer_seconds
        set_voice_reply(f"{st.session_state.timer_session} session resumed.")
        return
    if command in {"reset timer", "reset pomodoro"}:
        set_voice_mode("pomodoro")
        duration = (
            st.session_state.focus_minutes
            if st.session_state.timer_session == "Focus"
            else st.session_state.break_minutes
        )
        st.session_state.timer_running = False
        st.session_state.timer_paused = False
        st.session_state.timer_deadline = None
        st.session_state.timer_seconds = duration * 60
        set_voice_reply(f"{st.session_state.timer_session} timer reset.")
        return
    if command == "pause" and st.session_state.timer_running:
        set_voice_mode("pomodoro")
        st.session_state.timer_seconds = max(
            0, math.ceil(st.session_state.timer_deadline - time.time())
        )
        st.session_state.timer_running = False
        st.session_state.timer_paused = True
        st.session_state.timer_deadline = None
        st.session_state.speech_control = "pause"
        st.session_state.speech_control_id += 1
        set_voice_reply("Pomodoro paused.", speak=False)
        return
    if command == "pause":
        st.session_state.speech_control = "pause"
        st.session_state.speech_control_id += 1
        set_voice_reply("Speech paused.", speak=False)
        return
    if command in {"continue", "resume speaking"}:
        st.session_state.speech_control = "resume"
        st.session_state.speech_control_id += 1
        set_voice_reply("Continuing.", speak=False)
        return
    if command == "resume" and st.session_state.timer_paused:
        set_voice_mode("pomodoro")
        st.session_state.timer_running = True
        st.session_state.timer_paused = False
        st.session_state.timer_deadline = time.time() + st.session_state.timer_seconds
        set_voice_reply("Pomodoro resumed.")
        return
    if command == "resume":
        st.session_state.speech_control = "resume"
        st.session_state.speech_control_id += 1
        set_voice_reply("Speech resumed.", speak=False)
        return
    if command == "retry":
        st.session_state.pending_voice_text = ""
        st.session_state.voice_audio_version += 1
        set_voice_reply("Please say that again.")
        return
    if command == "confirm":
        set_voice_reply("Use Confirm below to confirm the recognized request.")
        return

    if command in {"repeat question", "repeat the question", "repeat card", "repeat flashcard"}:
        if st.session_state.voice_mode == "flashcards" and st.session_state.flashcards:
            card = st.session_state.flashcards[st.session_state.flashcard_index]
            set_voice_reply(card["q"])
        else:
            set_voice_reply(st.session_state.voice_reply or get_current_chunk())
        return
    if command in {"repeat", "repeat that", "say that again"}:
        if st.session_state.voice_mode == "flashcards" and st.session_state.flashcards:
            set_voice_reply(st.session_state.flashcards[st.session_state.flashcard_index]["q"])
            return
        set_voice_reply(st.session_state.voice_reply or get_current_chunk())
        return

    if "explain more simply" in command or "explain that more simply" in command:
        set_voice_mode("tutor")
        ask_tutor("Please explain your last explanation more simply, using short sentences and an everyday comparison.")
        return
    if "give me an example" in command or "give an example" in command:
        set_voice_mode("tutor")
        ask_tutor("Give me a concrete example of the topic we are discussing, based only on the study material.")
        return
    if command in {"explain this topic", "explain the current topic", "explain topic"}:
        set_voice_mode("tutor")
        ask_tutor("Explain the current study topic in simple language.")
        return

    if any(term in command for term in ("open tutor", "ai tutor", "open ai tutor", "tutor mode")):
        set_voice_mode("tutor")
        set_voice_reply("AI Tutor is ready. Ask a question about your uploaded study material.")
        return
    if "teach it back" in command or "feynman" in command:
        set_voice_mode("feynman")
        set_voice_reply("Teach It Back is ready. Explain the current topic in your own words.")
        return
    if "flashcard" in command and not command.startswith(("next ", "previous ")):
        set_voice_mode("flashcards")
        if not st.session_state.flashcards or any(
            term in command for term in ("generate", "create", "make")
        ):
            generate_flashcards()
        if st.session_state.flashcards:
            card = st.session_state.flashcards[st.session_state.flashcard_index]
            set_voice_reply(card["q"])
        return
    if "quiz" in command:
        set_voice_mode("quiz")
        if not st.session_state.quiz_questions or any(
            term in command for term in ("generate", "create", "make")
        ):
            generate_quiz()
        if not st.session_state.quiz_questions:
            return
        question = st.session_state.quiz_questions[st.session_state.quiz_index]
        set_voice_reply(
            question["question"] + " " + " ".join(
                f"Option {index + 1}: {option}." for index, option in enumerate(question["options"])
            )
        )
        return
    if "start break timer" in command:
        set_voice_mode("pomodoro")
        st.session_state.timer_session = "Break"
        st.session_state.timer_seconds = st.session_state.break_minutes * 60
        st.session_state.timer_running = True
        st.session_state.timer_paused = False
        st.session_state.timer_deadline = time.time() + st.session_state.timer_seconds
        set_voice_reply(f"{st.session_state.break_minutes}-minute break started.")
        return
    if "start focus timer" in command:
        set_voice_mode("pomodoro")
        st.session_state.timer_session = "Focus"
        st.session_state.timer_seconds = st.session_state.focus_minutes * 60
        st.session_state.timer_running = True
        st.session_state.timer_paused = False
        st.session_state.timer_deadline = time.time() + st.session_state.timer_seconds
        set_voice_reply(f"{st.session_state.focus_minutes}-minute focus session started.")
        return
    if "start pomodoro" in command:
        set_voice_mode("pomodoro")
        st.session_state.timer_running = True
        st.session_state.timer_paused = False
        st.session_state.timer_deadline = time.time() + st.session_state.timer_seconds
        set_voice_reply(f"{st.session_state.timer_session} session started.")
        return
    if "pomodoro" in command or "focus timer" in command or "break timer" in command:
        set_voice_mode("pomodoro")
        set_voice_reply(
            f"Pomodoro controls are ready. The current session is {st.session_state.timer_session}. "
            "Say start, pause, resume, reset, switch session, or set focus to a number of minutes."
        )
        return
    if "infographic" in command or "concept map" in command:
        set_voice_mode("infographic")
        if any(term in command for term in ("generate", "create", "make")):
            generate_infographic()
        else:
            set_voice_reply("Infographics are ready. Say generate infographic to create one from your PDF.")
        return
    if "progress" in command or "weak topic" in command or "my score" in command:
        set_voice_mode("progress")
        weak = ", ".join(st.session_state.weak_topics) if st.session_state.weak_topics else "none recorded yet"
        score = (
            f"Quiz score: {st.session_state.quiz_score} correct out of "
            f"{st.session_state.quiz_answer_count} answers. "
            f"Flashcard score: {st.session_state.flashcard_score} correct out of "
            f"{st.session_state.flashcard_answer_count} answers. "
        )
        set_voice_reply(
            score
            + f"Completed topics: {len(set(st.session_state.completed_topics))}. "
            + f"Topics to review: {weak}."
        )
        return

    if re.search(r"\b(set|make|change)\s+focus\b", command):
        match = re.search(r"\bfocus(?:\s+(?:to|for))?\s+(\d+)\s*(?:minutes?|mins?)?\b", command)
        if not match:
            set_voice_reply("Please say a focus duration, for example: set focus to 30 minutes.")
            return
        set_voice_mode("pomodoro")
        st.session_state.focus_minutes = max(1, int(match.group(1)))
        if st.session_state.timer_session == "Focus" and not st.session_state.timer_running:
            st.session_state.timer_seconds = st.session_state.focus_minutes * 60
        set_voice_reply(f"Focus duration set to {st.session_state.focus_minutes} minutes.")
        return
    if re.search(r"\b(set|make|change)\s+(?:the\s+)?break\b", command):
        match = re.search(r"\bbreak(?:\s+(?:to|for))?\s+(\d+)\s*(?:minutes?|mins?)?\b", command)
        if not match:
            set_voice_reply("Please say a break duration, for example: set break to 5 minutes.")
            return
        set_voice_mode("pomodoro")
        st.session_state.break_minutes = max(1, int(match.group(1)))
        if st.session_state.timer_session == "Break" and not st.session_state.timer_running:
            st.session_state.timer_seconds = st.session_state.break_minutes * 60
        set_voice_reply(f"Break duration set to {st.session_state.break_minutes} minutes.")
        return
    if command in {
        "start",
        "start timer",
        "start focus",
        "start break",
        "start focus timer",
        "start break timer",
    } and st.session_state.voice_mode == "pomodoro":
        st.session_state.timer_running = True
        st.session_state.timer_paused = False
        st.session_state.timer_deadline = time.time() + st.session_state.timer_seconds
        set_voice_reply(f"{st.session_state.timer_session} session started.")
        return
    if "reset" in command and st.session_state.voice_mode == "pomodoro":
        duration = (
            st.session_state.focus_minutes
            if st.session_state.timer_session == "Focus"
            else st.session_state.break_minutes
        )
        st.session_state.timer_running = False
        st.session_state.timer_paused = False
        st.session_state.timer_deadline = None
        st.session_state.timer_seconds = duration * 60
        set_voice_reply(f"{st.session_state.timer_session} timer reset.")
        return
    if "switch" in command and ("session" in command or "focus" in command or "break" in command):
        set_voice_mode("pomodoro")
        st.session_state.timer_session = "Break" if st.session_state.timer_session == "Focus" else "Focus"
        duration = (
            st.session_state.focus_minutes
            if st.session_state.timer_session == "Focus"
            else st.session_state.break_minutes
        )
        st.session_state.timer_seconds = duration * 60
        st.session_state.timer_deadline = time.time() + st.session_state.timer_seconds
        st.session_state.timer_running = True
        st.session_state.timer_paused = False
        set_voice_reply(f"Switched to a {duration}-minute {st.session_state.timer_session.lower()} session.")
        return

    if command in {
        "next", "next topic", "next chunk", "go next", "next question", "next card",
        "next flashcard", "go to next topic",
    }:
        if "topic" in command or "chunk" in command:
            if st.session_state.chunks:
                st.session_state.completed_topics.append(
                    f"Chunk {st.session_state.current_chunk_idx + 1}"
                )
            render_topic(st.session_state.current_chunk_idx + 1)
        elif st.session_state.voice_mode == "flashcards" and st.session_state.flashcards:
            move_flashcard(1)
            card = st.session_state.flashcards[st.session_state.flashcard_index]
            set_voice_reply(card["q"])
        elif st.session_state.voice_mode == "quiz" and st.session_state.quiz_questions:
            st.session_state.quiz_index = (st.session_state.quiz_index + 1) % len(
                st.session_state.quiz_questions
            )
            st.session_state.quiz_answered = False
            question = st.session_state.quiz_questions[st.session_state.quiz_index]
            set_voice_reply(
                question["question"] + " " + " ".join(question["options"])
            )
        else:
            if st.session_state.chunks:
                st.session_state.completed_topics.append(f"Chunk {st.session_state.current_chunk_idx + 1}")
            render_topic(st.session_state.current_chunk_idx + 1)
        return
    if command in {
        "previous", "previous topic", "previous chunk", "go back", "previous card",
        "previous question",
    }:
        if "topic" in command or "chunk" in command:
            render_topic(st.session_state.current_chunk_idx - 1)
        elif st.session_state.voice_mode == "flashcards" and st.session_state.flashcards:
            move_flashcard(-1)
            set_voice_reply(st.session_state.flashcards[st.session_state.flashcard_index]["q"])
        elif st.session_state.voice_mode == "quiz" and st.session_state.quiz_questions:
            st.session_state.quiz_index = (st.session_state.quiz_index - 1) % len(
                st.session_state.quiz_questions
            )
            st.session_state.quiz_answered = False
            question = st.session_state.quiz_questions[st.session_state.quiz_index]
            set_voice_reply(question["question"] + " " + " ".join(question["options"]))
        else:
            render_topic(st.session_state.current_chunk_idx - 1)
        return
    if any(phrase in command for phrase in ("read flashcard", "read card", "read cards")):
        if st.session_state.flashcards:
            set_voice_mode("flashcards")
            set_voice_reply(st.session_state.flashcards[st.session_state.flashcard_index]["q"])
        else:
            set_voice_reply("No flashcards are loaded. Say open flashcards to generate them.")
        return
    topic_match = re.search(r"\b(?:open|go to|read)\s+(?:topic|chunk)\s+(\d+)\b", command)
    if topic_match:
        render_topic(int(topic_match.group(1)) - 1)
        return
    topic_name_match = re.search(r"\b(?:open|go to|read)\s+(?:topic|chunk)\s+(.+)$", command)
    if topic_name_match:
        topic_name = topic_name_match.group(1).strip()
        matching_index = next(
            (index for index, chunk in enumerate(st.session_state.chunks) if topic_name in chunk.lower()),
            None,
        )
        if matching_index is None:
            set_voice_reply(
                f"I couldn't find a topic matching {topic_name}. Try a topic number or say next."
            )
        else:
            render_topic(matching_index)
        return
    if command in {"open topics", "topics", "open study", "study"}:
        set_voice_mode("topics")
        render_topic()
        return
    if "read current" in command or command == "read":
        if st.session_state.voice_mode == "flashcards" and st.session_state.flashcards:
            set_voice_reply(st.session_state.flashcards[st.session_state.flashcard_index]["q"])
        elif st.session_state.voice_mode == "quiz" and st.session_state.quiz_questions:
            question = st.session_state.quiz_questions[st.session_state.quiz_index]
            set_voice_reply(question["question"] + " " + " ".join(question["options"]))
        else:
            render_topic()
        return
    if "summarize" in command or "summary" in command:
        if source_required():
            set_voice_mode("tutor")
            ask_tutor("Summarize the uploaded study material concisely, preserving the key concepts.")
        return
    if "explain" in command and st.session_state.voice_mode != "feynman":
        set_voice_mode("tutor")
        ask_tutor(text)
        return
    if command in {"start", "begin"} and st.session_state.voice_mode == "quiz":
        if not st.session_state.quiz_questions:
            generate_quiz()
        question = st.session_state.quiz_questions[st.session_state.quiz_index]
        set_voice_reply(question["question"] + " " + " ".join(question["options"]))
        return
    if command in {
        "answer", "show answer", "show the answer", "reveal answer", "what is the answer", "tell me the answer",
    } and st.session_state.voice_mode == "flashcards":
        if st.session_state.flashcards:
            card = st.session_state.flashcards[st.session_state.flashcard_index]
            st.session_state.flashcard_revealed = True
            set_voice_reply(card["a"])
        return

    if st.session_state.voice_mode == "quiz" and st.session_state.quiz_questions:
        if st.session_state.quiz_answered:
            set_voice_reply("Say next to continue to the next question.")
        else:
            evaluate_quiz_answer(text)
        return
    if st.session_state.voice_mode == "flashcards" and st.session_state.flashcards:
        evaluate_flashcard_answer(text)
        return
    if st.session_state.voice_mode == "feynman":
        response = analyze_feynman_explanation(text)
        set_voice_reply(response)
        return
    if st.session_state.voice_mode == "tutor" or command.endswith("?"):
        ask_tutor(text)
        return
    if source_required():
        ask_tutor(text)


def process_recognized_transcript(transcript, confidence=None, request_id=None):
    transcript = str(transcript or "").strip()
    if not transcript:
        set_voice_reply("I didn't hear any words. Please try again.")
        return

    try:
        confidence = float(confidence)
    except (TypeError, ValueError):
        confidence = None
    if confidence is not None and not math.isfinite(confidence):
        confidence = None

    st.session_state.last_voice_transcript = transcript
    command = normalize_command(transcript)
    pending = st.session_state.pending_voice_text

    if pending and command in {"confirm", "yes", "correct", "do that"}:
        if confidence is None or confidence < 0.68:
            set_voice_reply("I couldn't clearly hear your confirmation. Please say Confirm again or press the button.")
            return
        st.session_state.pending_voice_text = ""
        try:
            pending_request_id = st.session_state.pending_voice_request_id
            st.session_state.pending_voice_request_id = ""
            process_voice_request(pending, request_id=pending_request_id)
        except GeminiAPIError as error:
            st.session_state.voice_error = str(error)
        except Exception:
            st.session_state.voice_error = "Could not complete the voice request. Please try again."
        return
    if pending and command in {"retry", "try again"}:
        st.session_state.pending_voice_text = ""
        st.session_state.pending_voice_request_id = ""
        st.session_state.last_voice_audio_hash = ""
        set_voice_reply("Please say that again.")
        return
    if pending:
        set_voice_reply("Please use Confirm or Retry for the request I just heard.")
        return
    if confidence is None or confidence < 0.68:
        st.session_state.pending_voice_text = transcript
        st.session_state.pending_voice_request_id = request_id or ""
        set_voice_reply(
            f"I heard: {transcript}. Is that what you meant? Say Confirm or Retry, "
            "or choose one of the buttons."
        )
        return

    try:
        st.session_state.voice_error = ""
        process_voice_request(transcript, request_id=request_id)
    except GeminiAPIError as error:
        st.session_state.voice_error = str(error)
    except Exception:
        st.session_state.voice_error = "Could not complete the voice request. Please try again."


def handle_voice_capture():
    with st.expander("🎙️ Voice controls", expanded=True):
        st.caption(
            "Start listening once for continuous conversation. Speak naturally; the microphone "
            "stays on until you stop it. AI answers require backend configuration."
        )
        st.selectbox(
            "Spoken language",
            options=list(VOICE_LANGUAGES.values()),
            format_func=lambda value: next(
                label for label, code in VOICE_LANGUAGES.items() if code == value
            ),
            key="voice_language",
        )
        voice_result = VOICE_COMPONENT(
            key="continuous_voice_component",
            data={
                "language": st.session_state.voice_language,
                "response_text": st.session_state.voice_reply,
                "response_id": st.session_state.voice_reply_id,
                "speak": st.session_state.voice_reply_speak,
                "control": st.session_state.speech_control,
                "control_id": st.session_state.speech_control_id,
            },
            height=110,
            on_listening_change=lambda: None,
            on_speech_change=lambda: None,
            on_browser_error_change=lambda: None,
        )
        browser_error = voice_result.browser_error
        if browser_error is not None:
            st.session_state.voice_error = str(browser_error) if browser_error else ""
        voice_event = voice_result.speech
        if isinstance(voice_event, dict):
            event_id = voice_event.get("id")
            processed_event_ids = st.session_state.processed_browser_voice_event_ids
            if event_id and event_id not in processed_event_ids:
                processed_event_ids.append(event_id)
                st.session_state.processed_browser_voice_event_ids = processed_event_ids[-100:]
                if voice_result.listening is True:
                    process_recognized_transcript(
                        voice_event.get("transcript"),
                        voice_event.get("confidence"),
                        request_id=str(event_id),
                    )
                    st.rerun()

        if st.session_state.last_voice_transcript:
            st.caption(f"Recognized speech: {st.session_state.last_voice_transcript}")

        pending_text = st.session_state.pending_voice_text
        if pending_text:
            st.markdown("**Recognized speech — please confirm:**")
            st.info(pending_text)
            confirm_col, retry_col = st.columns(2)
            if confirm_col.button("Confirm", key="confirm_voice_request", use_container_width=True):
                st.session_state.pending_voice_text = ""
                pending_request_id = st.session_state.pending_voice_request_id
                st.session_state.pending_voice_request_id = ""
                st.session_state.voice_audio_version += 1
                st.session_state.voice_error = ""
                try:
                    with st.spinner("Processing your confirmed request..."):
                        process_voice_request(pending_text, request_id=pending_request_id)
                except GeminiAPIError as error:
                    st.session_state.voice_error = str(error)
                except Exception:
                    st.session_state.voice_error = (
                        "Could not complete the voice request. Please try again."
                    )
                st.rerun()
            if retry_col.button("Retry", key="retry_voice_request", use_container_width=True):
                st.session_state.pending_voice_text = ""
                st.session_state.pending_voice_request_id = ""
                st.session_state.voice_audio_version += 1
                st.session_state.last_voice_audio_hash = ""
                st.session_state.voice_error = ""
                set_voice_reply("Please say that again.")
                st.rerun()

        with st.expander("Use one-turn recording (browser fallback)", expanded=False):
            st.caption(
                "Use this if continuous speech recognition is unavailable. The audio is "
                "transcribed by Gemini and always requires confirmation."
            )
            audio = st.audio_input(
                "Record a voice command, question, quiz answer, or explanation",
                key=f"voice_capture_{st.session_state.voice_audio_version}",
            )
            if audio is not None:
                audio_bytes = audio.getvalue()
                audio_hash = hashlib.sha256(audio_bytes).hexdigest()
                if audio_hash and audio_hash != st.session_state.last_voice_audio_hash:
                    st.session_state.last_voice_audio_hash = audio_hash
                    st.session_state.voice_error = ""
                    try:
                        with st.spinner("Transcribing your voice..."):
                            transcript = transcribe_voice_with_gemini(
                                audio_bytes, getattr(audio, "type", "audio/wav")
                            )
                        process_recognized_transcript(
                            transcript,
                            request_id=f"audio-{audio_hash}",
                        )
                        st.rerun()
                    except GeminiAPIError as error:
                        st.session_state.voice_error = str(error)
                    except Exception:
                        st.session_state.voice_error = (
                            "Could not process microphone audio. Please try again."
                        )

        if st.session_state.voice_mode != "topics":
            st.caption(f"Voice mode: **{st.session_state.voice_mode.replace('_', ' ').title()}**")


@st.fragment(run_every=1)
def render_pomodoro():
    timer_completed = False
    if st.session_state.timer_running and st.session_state.timer_deadline is not None:
        remaining = max(0, math.ceil(st.session_state.timer_deadline - time.time()))
        st.session_state.timer_seconds = remaining
        if remaining == 0:
            st.session_state.timer_running = False
            st.session_state.timer_paused = False
            st.session_state.timer_deadline = None
            st.session_state.timer_notice = (
                f"{st.session_state.timer_session} session complete. "
                "Take a moment to stretch and switch sessions when ready."
            )
            st.session_state.timer_notice_id += 1
            timer_completed = True
            if st.session_state.timer_session == "Focus":
                st.session_state.timer_completion_count += 1

    minutes, seconds = divmod(st.session_state.timer_seconds, 60)
    st.markdown(f"### ⏱️ Pomodoro · {st.session_state.timer_session}")
    st.metric("Time remaining", f"{minutes:02d}:{seconds:02d}")
    focus_col, break_col = st.columns(2)
    focus_value = focus_col.number_input(
        "Focus minutes", min_value=1, max_value=180, value=st.session_state.focus_minutes, step=1,
        key="focus_minutes_input",
    )
    break_value = break_col.number_input(
        "Break minutes", min_value=1, max_value=60, value=st.session_state.break_minutes, step=1,
        key="break_minutes_input",
    )
    if focus_value != st.session_state.focus_minutes:
        st.session_state.focus_minutes = focus_value
        if st.session_state.timer_session == "Focus" and not st.session_state.timer_running:
            st.session_state.timer_seconds = focus_value * 60
    if break_value != st.session_state.break_minutes:
        st.session_state.break_minutes = break_value
        if st.session_state.timer_session == "Break" and not st.session_state.timer_running:
            st.session_state.timer_seconds = break_value * 60

    start_col, pause_col, switch_col = st.columns(3)
    if start_col.button("Start", key="pomodoro_start", use_container_width=True):
        st.session_state.timer_running = True
        st.session_state.timer_paused = False
        st.session_state.timer_deadline = time.time() + st.session_state.timer_seconds
    if pause_col.button("Pause", key="pomodoro_pause", use_container_width=True):
        if st.session_state.timer_running and st.session_state.timer_deadline is not None:
            st.session_state.timer_seconds = max(
                0, math.ceil(st.session_state.timer_deadline - time.time())
            )
        st.session_state.timer_running = False
        st.session_state.timer_paused = True
        st.session_state.timer_deadline = None
    if switch_col.button("Switch session", key="pomodoro_switch", use_container_width=True):
        st.session_state.timer_session = (
            "Break" if st.session_state.timer_session == "Focus" else "Focus"
        )
        duration = (
            st.session_state.focus_minutes
            if st.session_state.timer_session == "Focus"
            else st.session_state.break_minutes
        )
        st.session_state.timer_seconds = duration * 60
        st.session_state.timer_deadline = time.time() + st.session_state.timer_seconds
        st.session_state.timer_running = True
        st.session_state.timer_paused = False

    timer_col1, timer_col2 = st.columns(2)
    if timer_col1.button("− 1 min", key="pomodoro_minus_one"):
        st.session_state.timer_seconds = max(0, st.session_state.timer_seconds - 60)
        if st.session_state.timer_running:
            st.session_state.timer_deadline = time.time() + st.session_state.timer_seconds
    if timer_col2.button("Reset", key="pomodoro_reset"):
        duration = (
            st.session_state.focus_minutes
            if st.session_state.timer_session == "Focus"
            else st.session_state.break_minutes
        )
        st.session_state.timer_seconds = duration * 60
        st.session_state.timer_running = False
        st.session_state.timer_paused = False
        st.session_state.timer_deadline = None

    st.caption(f"Completed focus sessions: {st.session_state.timer_completion_count}")
    if st.session_state.timer_notice:
        if st.session_state.timer_notified_id != st.session_state.timer_notice_id:
            st.toast(st.session_state.timer_notice)
            speak_out_loud(st.session_state.timer_notice, "🔊 Listen to notification")
            st.session_state.timer_notified_id = st.session_state.timer_notice_id
    if timer_completed:
        set_voice_reply(st.session_state.timer_notice)
        st.rerun()


with st.sidebar:
    st.header("📚 Study Setup")
    input_mode = st.radio(
        "Choose Study Input:", ["Upload PDF", "Paste Chapter Text"], horizontal=True
    )
    if input_mode == "Upload PDF":
        uploaded_pdf = st.file_uploader("Upload Chapter PDF", type=["pdf"])
        if uploaded_pdf is not None and st.button(
            "Split PDF into Pomodoro Chunks", use_container_width=True
        ):
            try:
                with st.spinner("Reading and chunking PDF..."):
                    chunks, source_text = extract_pdf_chunks(uploaded_pdf)
                st.session_state.chunks = chunks
                st.session_state.source_text = source_text
                st.session_state.doc_title = uploaded_pdf.name
                st.session_state.current_chunk_idx = 0
                st.session_state.infographic_text = ""
                st.session_state.flashcards = []
                st.session_state.quiz_questions = []
                reset_study_voice_context()
                st.success(f"Created {len(chunks)} study chunks!")
            except Exception as error:
                st.error(f"Could not read the PDF: {error}")
    else:
        custom_title = st.text_input("Chapter Title", value="My Study Chapter")
        pasted_text = st.text_area(
            "Paste text from any PDF or website:",
            height=130,
            placeholder="Open your PDF, press Ctrl+A then Ctrl+C, and paste here...",
        )
        if st.button("Split Text into Pomodoro Chunks", use_container_width=True):
            words = pasted_text.split()
            if not words:
                st.warning("Please paste some text first!")
            else:
                st.session_state.chunks = split_words_into_chunks(words, 220)
                st.session_state.source_text = pasted_text.strip()
                st.session_state.doc_title = custom_title
                st.session_state.current_chunk_idx = 0
                st.session_state.infographic_text = ""
                st.session_state.flashcards = []
                st.session_state.quiz_questions = []
                reset_study_voice_context()
                st.success(f"Created {len(st.session_state.chunks)} study chunks!")

    st.divider()
    st.subheader("🔑 AI Settings (For Live Voice)")
    if get_api_key():
        st.success("Live Voice & Gemini AI Active")
    else:
        st.info("AI features require backend configuration (GEMINI_API_KEY).")

    st.divider()
    st.session_state.language_pref = st.selectbox(
        "Preferred Explanation Language",
        ["English + Telugu (Tenglish)", "English + Hindi (Hinglish)", "Simple English"],
        key="language_preference",
    )

st.markdown('<div class="main-header">🎓 Voice AI Study Engine</div>', unsafe_allow_html=True)
st.markdown(
    f'<div class="sub-header">{html.escape(st.session_state.doc_title)}</div>',
    unsafe_allow_html=True,
)

if not st.session_state.source_text:
    st.info("Upload a text-based PDF or paste chapter text in the sidebar to begin.")

handle_voice_capture()

if st.session_state.voice_error:
    st.error(st.session_state.voice_error)

if st.session_state.voice_reply:
    st.markdown("**Voice assistant**")
    st.info(st.session_state.voice_reply)
    if (
        st.session_state.voice_reply_id > st.session_state.voice_spoken_id
        and st.session_state.voice_reply_speak
    ):
        speak_out_loud(st.session_state.voice_reply, "🔊 Listen to response")
        st.session_state.voice_spoken_id = st.session_state.voice_reply_id
    elif st.session_state.voice_reply_id > st.session_state.voice_spoken_id:
        st.session_state.voice_spoken_id = st.session_state.voice_reply_id
if st.session_state.speech_control_id > st.session_state.speech_control_done_id:
    control_speech(st.session_state.speech_control)
    st.session_state.speech_control_done_id = st.session_state.speech_control_id

tab_labels = [
    "📖 Study Chunk",
    "🗺️ Visual Infographic",
    "🃏 Flashcards",
    "🎤 Teach It Back",
    "📝 Quiz",
    "🤖 AI Tutor",
    "📊 Progress",
]
if "main_tabs" not in st.session_state:
    st.session_state.main_tabs = VOICE_TAB_LABELS[st.session_state.voice_mode]
tab_study, tab_visual, tab_cards, tab_explain, tab_quiz, tab_tutor, tab_progress = st.tabs(
    tab_labels,
    default=VOICE_TAB_LABELS[st.session_state.voice_mode],
    key="main_tabs",
    on_change="rerun",
)

with tab_study:
    top_left, top_right = st.columns([3, 1])
    with top_right:
        render_pomodoro()
    with top_left:
        chunks = st.session_state.chunks
        if chunks:
            current_idx = min(st.session_state.current_chunk_idx, len(chunks) - 1)
            st.session_state.current_chunk_idx = current_idx
            st.markdown(f"### Topic {current_idx + 1} of {len(chunks)}")
            st.markdown(
                f'<div class="chunk-box">{html.escape(chunks[current_idx]).replace(chr(10), "<br>")}</div>',
                unsafe_allow_html=True,
            )
            speak_out_loud(chunks[current_idx], "🔊 Listen to this topic")
            nav_left, nav_right = st.columns(2)
            if nav_left.button("⬅️ Previous", disabled=current_idx == 0, use_container_width=True):
                st.session_state.current_chunk_idx -= 1
                st.rerun()
            if nav_right.button(
                "Next ➡️", disabled=current_idx >= len(chunks) - 1, use_container_width=True
            ):
                st.session_state.current_chunk_idx += 1
                st.session_state.completed_topics.append(f"Chunk {current_idx + 1}")
                st.rerun()
        else:
            st.write("Study topics will appear here after you load a PDF or paste text.")

with tab_visual:
    st.markdown("### Visual concept map")
    if st.session_state.infographic_text:
        st.markdown(st.session_state.infographic_text)
    else:
        st.info("Generate an infographic from your uploaded study material.")
    if st.button("✨ Generate a new infographic"):
        try:
            with st.spinner("Generating infographic from your study material..."):
                generate_infographic()
            st.rerun()
        except GeminiAPIError as error:
            st.error(str(error))

with tab_cards:
    st.markdown("### Practice flashcards")
    if st.button("✨ Generate flashcards for this chunk"):
        try:
            with st.spinner("Generating flashcards..."):
                generate_flashcards()
            st.success("Flashcards generated!")
        except GeminiAPIError as error:
            st.error(str(error))

    cards = st.session_state.flashcards
    if not cards:
        st.info("No flashcards available yet. Generate them from your study material.")
    else:
        st.session_state.flashcard_index %= len(cards)
        card = cards[st.session_state.flashcard_index]
        st.markdown(f"**Card {st.session_state.flashcard_index + 1} of {len(cards)}**")
        st.markdown(f"### {card['q']}")
        speak_out_loud(card["q"], "🔊 Read flashcard")
        answer_key = f"flashcard_manual_answer_{st.session_state.flashcard_index}"
        st.text_input("Your answer", key=answer_key)
        eval_col, reveal_col, previous_col, next_col = st.columns(4)
        if eval_col.button("Check answer", key="check_flashcard_answer"):
            try:
                with st.spinner("Checking your answer..."):
                    result = evaluate_answer(
                        {"q": card["q"], "a": card["a"]},
                        st.session_state[answer_key],
                    )
                if result["correct"]:
                    st.session_state.flashcard_score += 1
                else:
                    add_weak_topic(card["q"])
                st.session_state.flashcard_answer_count += 1
                st.session_state.flashcard_feedback = result["feedback"]
            except GeminiAPIError as error:
                st.error(str(error))
        if reveal_col.button("Reveal answer", key="reveal_flashcard_answer"):
            st.session_state.flashcard_revealed = True
        if st.session_state.flashcard_revealed:
            st.markdown(f"**Answer:** {card['a']}")
        if st.session_state.flashcard_feedback:
            st.info(st.session_state.flashcard_feedback)
        if previous_col.button("Previous flashcard", key="previous_flashcard"):
            move_flashcard(-1)
            st.rerun()
        if next_col.button("Next flashcard", key="next_flashcard"):
            move_flashcard(1)
            st.rerun()
        st.caption(f"Correct flashcard answers: {st.session_state.flashcard_score}")

with tab_explain:
    st.markdown("### Feynman technique")
    st.write(
        "Explain this chunk in your own words. Record it below, then compare it with the source topic."
    )
    chunk = get_current_chunk()
    if chunk:
        st.markdown(
            f'<div class="chunk-box">{html.escape(chunk).replace(chr(10), "<br>")}</div>',
            unsafe_allow_html=True,
        )
    audio = st.audio_input("Record your explanation", key="teach_it_back_audio")
    if audio is not None:
        audio_bytes = audio.getvalue()
        audio_hash = hashlib.sha256(audio_bytes).hexdigest()
        if audio_hash and audio_hash != st.session_state.teach_audio_hash:
            st.session_state.teach_audio_hash = audio_hash
            try:
                with st.spinner("Transcribing your explanation..."):
                    st.session_state.spoken_transcript = transcribe_voice_with_gemini(
                        audio_bytes, getattr(audio, "type", "audio/wav")
                    )
            except GeminiAPIError as error:
                st.error(str(error))
    if st.session_state.spoken_transcript:
        st.markdown("**Your transcript**")
        st.write(st.session_state.spoken_transcript)
        if st.button("Get AI feedback"):
            try:
                with st.spinner("Analyzing your explanation..."):
                    analyze_feynman_explanation(st.session_state.spoken_transcript)
            except GeminiAPIError as error:
                st.error(str(error))
    if st.session_state.feynman_feedback:
        st.markdown("**Tutor feedback**")
        st.markdown(st.session_state.feynman_feedback)
        speak_out_loud(st.session_state.feynman_feedback, "🔊 Listen to feedback")

with tab_quiz:
    st.markdown("### Study quiz")
    if st.button("✨ Generate quiz from this study material"):
        try:
            with st.spinner("Generating quiz..."):
                generate_quiz()
            st.success("Quiz generated!")
        except GeminiAPIError as error:
            st.error(str(error))
    questions = st.session_state.quiz_questions
    if questions:
        st.session_state.quiz_index %= len(questions)
        question = questions[st.session_state.quiz_index]
        st.markdown(
            f"**Question {st.session_state.quiz_index + 1} of {len(questions)}** "
            f"· Score: {st.session_state.quiz_score}"
        )
        st.markdown(f"### {question['question']}")
        speak_out_loud(
            question["question"] + ". " + ". ".join(question["options"]),
            "🔊 Read quiz question",
        )
        selected_answer = st.radio(
            "Choose your answer", question["options"], key=f"quiz_choice_{st.session_state.quiz_index}"
        )
        if st.button("Submit answer", key="submit_quiz_answer"):
            if not st.session_state.quiz_answered:
                if selected_answer.strip().lower() == question["answer"].strip().lower():
                    st.session_state.quiz_score += 1
                    st.success("Correct. " + question["explanation"])
                else:
                    add_weak_topic(question.get("topic") or question["question"])
                    st.error(f"Not quite. The answer is {question['answer']}. {question['explanation']}")
                st.session_state.quiz_answer_count += 1
                st.session_state.quiz_answered = True
            else:
                st.info("This question has already been answered. Move to the next question.")
        if st.button("Next question", key="next_quiz_question"):
            st.session_state.quiz_index = (st.session_state.quiz_index + 1) % len(questions)
            st.session_state.quiz_answered = False
            st.rerun()
    else:
        st.info("Generate a quiz from your PDF or pasted chapter text.")

with tab_tutor:
    st.markdown("### AI Tutor")
    st.write("Ask questions about your uploaded study material. Voice turns are available above.")
    if not st.session_state.source_text:
        st.info("Load a PDF or paste chapter text to start an AI Tutor conversation.")
    st.text_input("Ask the AI Tutor", key="tutor_prompt")
    if st.button(
        "Ask AI Tutor",
        key="ask_ai_tutor_button",
        on_click=queue_tutor_submission,
    ):
        question = st.session_state.pending_tutor_question
        st.session_state.pending_tutor_question = ""
        if question:
            request_id = f"manual-{st.session_state.tutor_submission_id}"
            try:
                with st.spinner("Tutor is thinking..."):
                    ask_ai_tutor(question, request_id=request_id)
            except GeminiAPIError as error:
                st.error(str(error))
    for role, message in st.session_state.tutor_history:
        with st.chat_message(role):
            st.markdown(message)
            if role == "assistant":
                speak_out_loud(message, "🔊 Listen to tutor")

with tab_progress:
    st.markdown("### Study progress")
    st.metric("Completed focus sessions", st.session_state.timer_completion_count)
    progress_col1, progress_col2 = st.columns(2)
    progress_col1.metric(
        "Quiz score",
        f"{st.session_state.quiz_score} / {st.session_state.quiz_answer_count}",
    )
    progress_col2.metric(
        "Flashcard score",
        f"{st.session_state.flashcard_score} / {st.session_state.flashcard_answer_count}",
    )
    completed = sorted(set(st.session_state.completed_topics))
    st.write("**Topics reviewed:** " + (", ".join(completed) if completed else "None yet"))
    st.write(
        "**Topics to review:** "
        + (", ".join(st.session_state.weak_topics) if st.session_state.weak_topics else "None recorded yet")
    )
    if st.session_state.weak_topics:
        speak_out_loud("Topics to review: " + ". ".join(st.session_state.weak_topics))

