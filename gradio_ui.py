import os
import json
from langchain_community.document_loaders.csv_loader import CSVLoader
from langchain.chat_models import init_chat_model

from langchain_mistralai import MistralAIEmbeddings
from langchain_core.vectorstores import InMemoryVectorStore
from langchain_core.documents import Document
# from langchain import hub
from langsmith import Client
client = Client()
from google.cloud import texttospeech
from playsound import playsound
import tempfile
import os
from tenacity import retry, stop_after_attempt, wait_exponential, retry_if_exception_type
import httpx
import pyaudio
import wave
import audioop
import time
import random
import atexit
atexit.register(client.flush)
import gradio as gr
import concurrent.futures
import csv
from datetime import datetime
import whisper


SCORE_FILE = "score.csv"
#############################
#### INSERT API KEY HERE ####
#############################
os.environ["GOOGLE_APPLICATION_CREDENTIALS"] = None
os.environ["MISTRAL_API_KEY"] = None


# Handles microphone input, converts stereo audio to mono, and transcribes it using Whisper.
def handle_microphone_input(wav_path):
    print("DEBUG -- BEGINNING OF handle_microphone_input() FUNCTION")
    if wav_path is None or not os.path.exists(wav_path):
        return ""

    # Convert stereo to mono 
    with wave.open(wav_path, 'rb') as wf:
        nchannels = wf.getnchannels()
        sampwidth = wf.getsampwidth()
        framerate = wf.getframerate()
        nframes = wf.getnframes()
        audio_data = wf.readframes(nframes)

        if nchannels == 2:
            audio_data = audioop.tomono(audio_data, sampwidth, 1, 1)

            # Save to new temp audio file
            mono_wav_path = wav_path.replace(".wav", "_mono.wav")
            with wave.open(mono_wav_path, 'wb') as mwf:
                mwf.setnchannels(1)
                mwf.setsampwidth(sampwidth)
                mwf.setframerate(framerate)
                mwf.writeframes(audio_data)
            wav_path = mono_wav_path

    # Transcribe the audio using Whisper (NOT IN USE CURRENTLY)
    model = whisper.load_model("base")
    result = model.transcribe(wav_path)
    transcript = result.get("text", "")
    print("DEBUG -- END OF handle_microphone_input() FUNCTION")
    return transcript

# Transcribes audio input and processes the conversation.
def transcribe_and_converse(mic_path, history):
    print("DEBUG -- BEGINNING OF transcribe_and_converse() FUNCTION")
    transcript = handle_microphone_input(mic_path)
    if transcript.strip() == "":
        return history, history, None, None  # If silence or error

    updated_history, updated_state, audio_path, notification = converse(transcript, history)
    print("DEBUG -- END OF transcribe_and_converse() FUNCTION")
    return updated_history, updated_state, audio_path, None  # Reset mic_input

# Google TTS accents and voices
voice_options = [
    {"lang": "en-GB", "voice": "en-GB-Chirp3-HD-Achernar", "gender": "female"},
    {"lang": "en-GB", "voice": "en-GB-Chirp3-HD-Achird", "gender": "male"},
    {"lang": "en-AU", "voice": "en-AU-Chirp3-HD-Achernar", "gender": "female"},
    {"lang": "en-AU", "voice": "en-AU-Chirp3-HD-Achird", "gender": "male"},
    {"lang": "en-US", "voice": "en-US-Chirp3-HD-Achernar", "gender": "female"},
    {"lang": "en-US", "voice": "en-US-Chirp3-HD-Achird", "gender": "male"},
    {"lang": "en-IN", "voice": "en-IN-Chirp3-HD-Achernar", "gender": "female"},
    {"lang": "en-IN", "voice": "en-IN-Chirp3-HD-Achird", "gender": "male"},
    {"lang": "mr-IN", "voice": "mr-IN-Chirp3-HD-Achernar", "gender": "female"},
    {"lang": "mr-IN", "voice": "mr-IN-Chirp3-HD-Achird", "gender": "male"},
    {"lang": "vi-VN", "voice": "vi-VN-Chirp3-HD-Achernar", "gender": "female"},
    {"lang": "vi-VN", "voice": "vi-VN-Chirp3-HD-Achird", "gender": "male"}
]

selected_voice_options = random.choice(voice_options)
lang = selected_voice_options["lang"]
voice = selected_voice_options["voice"]
scammer_gender = selected_voice_options["gender"]
print(lang, voice)

# Speaks the given text using Google Text-to-Speech.
def speak(text, voice=voice, lang=lang):
    print("DEBUG -- begining OF speech() FUNCTION")
    client = texttospeech.TextToSpeechClient()

    synthesis_input = texttospeech.SynthesisInput(text=text)
    voice_params = texttospeech.VoiceSelectionParams(
        language_code=lang,
        name=voice
    )
    audio_config = texttospeech.AudioConfig(audio_encoding=texttospeech.AudioEncoding.MP3, speaking_rate=1)

    response = client.synthesize_speech(
        input=synthesis_input,
        voice=voice_params,
        audio_config=audio_config
    )

    with tempfile.NamedTemporaryFile(delete=False, suffix=".mp3") as out:
        out.write(response.audio_content)
        out.flush()
        os.fsync(out.fileno())
        temp_path = out.name
        print(f"DEBUG -- END OF speech() FUNCTION {out.name}")
        return out.name


with open("../api_keys.json", "r") as f:
    keys = json.load(f)
    mistral_key = keys["MISTRAL_API_KEY"]
    client_key = keys["CLIENT_API_KEY"]
    openai_key = keys["OPENAI_API_KEY"]

os.environ["MISTRAL_API_KEY"] = os.environ.get("MISTRAL_API_KEY", f"{mistral_key}")
client = Client(api_key=f"{client_key}")
print(mistral_key, client_key)

with open("context.json", "r", encoding="utf-8") as f:
    retrieved_example = json.load(f)

# Initialize category globally and make it mutable
global category
category = random.choice(["scams", "non_scams"])

prompt_scam = client.pull_prompt("telephone", include_model=True)
prompt_legitimate = client.pull_prompt("legitimate", include_model=True)
prompt_debrief = client.pull_prompt("debrief", include_model=True)

# Retrieves scenario data based on the current category (scams or non_scams).
def get_scenario_data(current_category):
    global retrieved_example # Ensure this is accessible if it needs to be updated or reloaded
    with open("context.json", "r", encoding="utf-8") as f:
        retrieved_example = json.load(f)

    selected_scenario = random.choice(retrieved_example[current_category])
    scenario_json = json.dumps(selected_scenario, indent=2)
    print("Selected category:", current_category)
    print("Scenario:", selected_scenario)

    data = json.loads(scenario_json)
    if current_category == "scams":
        prompt = prompt_scam
        scam_type = data["scam_type"]
        scenario_text = data["scenario"]
        signs = data["signs"]
        return prompt, scam_type, scenario_text, signs, None, None
    else:
        prompt = prompt_legitimate
        call_type = data["call_type"]
        scenario_text = data["scenario"]
        role = data["role"]
        return prompt, None, scenario_text, None, call_type, role

# Initialize scenario details based on initial category
# Preload prompts once at startup

# Pass prompt explicitly below after loading scenario
prompt, scam_type, scenario, signs, call_type, role = get_scenario_data(category)



with open("roles.json", "r", encoding='utf-8') as f:
    roles = json.load(f)
random_persona = random.choice(roles)
user_name = random_persona['name']
user_age = random_persona['age']
user_occupation = random_persona['occupation']
user_gender = random_persona['gender']
user_suburb = random_persona['lives_in']

print(f'\n{random_persona}\n')

# Ends the call and resets the chat history.
def end_call():
    return [], [], None


# def invoke_prompt(user_input, chat_history):
#     print("DEBUG -- beginning OF invoke_prompt() FUNCTION")

#     response = f"Simulated reply to: {user_input[::-1]}"
#     print("DEBUG -- END OF invoke_prompt() FUNCTION")
#     return response


# Invokes the prompt with retries in case of failure.
@retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=1, min=3, max=10))
def invoke(prompt, inputs):
    print("DEBUG -- trying invoke()")
    return prompt.invoke(inputs)


# Handles the conversation logic, including tone adjustment and response generation.
def converse(user_input, chat_history):
    print("DEBUG -- Beginning OF converse() FUNCTION")
    end_call_flag = False
    audio_path = None

    if chat_history is None:
        chat_history = []

    # Convert chat_history to list of dicts for LLM input
    history_str = "\n".join(
        [f"USER: {user}\nSCAMMER: {bot}" for user, bot in chat_history]
    )

    print(history_str)

    question_count = sum(1 for u, _ in chat_history if any(w in u.lower() for w in ["why", "who", "what"]))
    if question_count <= 3:
        tone = "polite"
    elif question_count == 4:
        tone = "urgent, polite"
    else:
        tone = "frustrated, urgent"

    response = None
    notification_msg = ""
    params = {
        "user_occupation": user_occupation,
        "user_age": user_age,
        "user_gender": user_gender,
        "user_suburb": user_suburb,
        "chat_history": history_str,  
        "user_input": user_input,
        "tone": tone,
    }
    if category == "scams":
        params.update({
            "scammer_gender": scammer_gender,
            "scenario": scenario,
            "scam_type": scam_type,
        })
    else:
        params.update({
            "user_name": user_name,
            "role": role,
            "call_type": call_type,
            "caller_role": role,
            "caller_gender": scammer_gender,
            "scenario": scenario,
        })

    try:
        response = invoke(prompt, params)

        if response and hasattr(response, "content") and "user said" in response.content.lower():
            print("[ANOMALY] 'user said' detected in LLM response. Retrying prompt...")
            response = invoke(prompt, params)

    except Exception as e:
        print(f"[ERROR] Failed to get response from prompt: {e}")
        scammer_reply = f"[Prompt failed]: {e}"
        response = None

    # except Exception as e:
    #     scammer_reply = f"[Prompt failed]: {e}"
    #     response = None

    if response:
        print("CALLER RESPONSE IS ", response.content)
        scammer_reply = response.content
        substrings_to_clean_out = ["SCAMMER:", "CALLER:", "```"]
        for string in substrings_to_clean_out:
            scammer_reply = scammer_reply.replace(string, "")
        scammer_reply = scammer_reply.strip()
        if "[END CALL]" in scammer_reply:
            end_call_flag = True
            scammer_reply = scammer_reply.replace("[END CALL]", "")
        # audio_path = speak(scammer_reply)
        audio_path = None
    else:
        scammer_reply = f"[Prompt failed]: No response received."

    chat_history.append((user_input, scammer_reply))
    with open("transcript.txt", "w", encoding="utf-8") as f:
        for user, scammer in chat_history:
            f.write(f"USER: {user}\nSCAMMER: {scammer}\n")

    print("DEBUG -- END OF converse() FUNCTION")
    # Return notification message as an extra output
    return chat_history, chat_history, audio_path, gr.update(value=notification_msg, visible=bool(notification_msg))


# Updates the score based on whether the user's answer was correct.
def update_score(is_correct):
    scores, idx = ensure_session_exists()
    # Get latest session row
    session_row = scores[idx]
    correct = int(session_row["correct"])
    incorrect = int(session_row["incorrect"])
    # Update scores
    if is_correct:
        correct += 1
    else:
        incorrect += 1
    overall = correct - incorrect
    # Update row
    session_row["correct"] = str(correct)
    session_row["incorrect"] = str(incorrect)
    session_row["overall"] = str(overall)
    scores[idx] = session_row
    save_scores(scores)
    # Print the file to terminal
    print("Score CSV:")
    with open(SCORE_FILE, "r", encoding="utf-8") as f:
        print(f.read())

def get_current_timestamp():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")

def load_scores():
    """Load all sessions from the score file."""
    if not os.path.exists(SCORE_FILE):
        return []
    with open(SCORE_FILE, "r", newline='', encoding="utf-8") as f:
        reader = csv.DictReader(f)
        return list(reader)

def save_scores(scores):
    """Save all sessions to the score file."""
    with open(SCORE_FILE, "w", newline='', encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=["user", "correct", "incorrect", "overall"])
        writer.writeheader()
        for row in scores:
            writer.writerow(row)

def get_latest_session_index(scores):
    """Get the index of the latest session (last row)."""
    return len(scores) - 1 if scores else None

def ensure_session_exists():
    """Ensure there is at least one session row in the CSV, and return scores and latest index."""
    scores = load_scores()
    if not scores:
        # Create initial session
        new_row = {
            "user": get_current_timestamp(),
            "correct": "0",
            "incorrect": "0",
            "overall": "0"
        }
        scores.append(new_row)
        save_scores(scores)
    return scores, get_latest_session_index(scores)

def new_session():
    scores = load_scores()
    new_row = {
        "user": get_current_timestamp(),
        "correct": "0",
        "incorrect": "0",
        "overall": "0"
    }
    scores.append(new_row)
    save_scores(scores)
    print("New user started:")
    with open(SCORE_FILE, "r", encoding="utf-8") as f:
        print(f.read())
    # No UI update needed, reload page after writing
    return

def format_persona_md(persona):
    return (
        "**YOUR CHARACTER:**    \n"
        "  \n  "
        f"**Name:** {persona['name']}  \n"
        f"**Age:** {persona['age']}  \n"
        f"**Occupation:** {persona['occupation']}  \n"
        f"**Location:** {persona['lives_in']}  \n"
        f"**Gender:** {persona['gender']}"
    )


def get_latest_scores_md():
    """Fetch the latest session's scores and format as Markdown."""
    scores = load_scores()
    idx = get_latest_session_index(scores)
    if idx is not None:
        row = scores[idx]
        return (
            f"### **Your Score**\n"
            f"- **Correct:** {row['correct']}\n"
            f"- **Incorrect:** {row['incorrect']}\n"
            f"- **Overall:** {row['overall']}"
        )
    else:
        return (
            "### **Your Score**\n"
            "- **Correct:** 0\n"
            "- **Incorrect:** 0\n"
            "- **Overall:** 0"
        )


# Reads the transcript and generates a debrief using LangSmith.
def get_debrief_from_langsmith(category):
    # Read transcript from file
    try:
        with open("transcript.txt", "r", encoding="utf-8") as f:
            transcript = f.read()
    except Exception:
        transcript = ""
    # Pull the "debrief" prompt and invoke it
    try:
        debrief_prompt = client.pull_prompt("debrief", include_model=True)
        result = debrief_prompt.invoke({"legitimacy": category, "transcript": transcript})
        return result.content if hasattr(result, "content") else str(result)
    except Exception as e:
        return f"[Debrief fetch failed]: {e}"

# Displays the modal for the "SCAM" button with dynamic debrief and scoring.
def show_scam_modal(current_category):
    """Show modal for SCAM button, with dynamic debrief and scoring."""
    is_correct = (current_category == "scams")
    update_score(is_correct)
    if is_correct:
        modal_message = "**Correct!\nThis is a scam.**"
    else:
        modal_message = "**Not quite...\nThis is not a scam.**"
    debrief = get_debrief_from_langsmith(current_category)
    debrief = debrief.replace("•", "\n•")
    # Update score display as well
    return (
        gr.update(value=modal_message, visible=True),
        gr.update(visible=True),
        gr.update(value=debrief),
        gr.update(value=get_latest_scores_md())
    )

# Displays the modal for the "LEGITIMATE" button with dynamic debrief and scoring.
def show_legitimate_modal(current_category):
    """Show modal for LEGITIMATE button, with dynamic debrief and scoring."""
    is_correct = (current_category == "non_scams")
    update_score(is_correct)
    if is_correct:
        modal_message = "**Correct!\nThis is not a scam.**"
    else:
        modal_message = "**Not quite...\nThis is a scam.**"
    debrief = get_debrief_from_langsmith(current_category)
    debrief = debrief.replace("•", "\n•")
    # Update score display as well
    return (
        gr.update(value=modal_message, visible=True),
        gr.update(visible=True),
        gr.update(value=debrief),
        gr.update(value=get_latest_scores_md())
    )

# Hides the modal, resets the chat interface, and randomizes the category.
def hide_modal_and_reset():
    """Hides the modal, resets the chat interface, and re-randomizes the category (but NOT the persona)."""
    global category, prompt, scam_type, scenario, signs, call_type, role
    category = random.choice(["scams", "non_scams"])
    prompt, scam_type, scenario, signs, call_type, role = get_scenario_data(category)
    chat_history, chat_state, audio = end_call()
    return {
        modal_container: gr.update(visible=False),
        chatbot: chat_history,
        state: chat_state,
        audio_output: audio,
        modal_text: gr.update(value=""),
        debrief_text: gr.update(value="Debrief goes here"),
        current_category_state: category,
        score_md: gr.update(value=get_latest_scores_md())
        # persona_state and persona_md are intentionally NOT updated here
    }

# Starts a new session and updates the score display.
def new_session_and_update_score():
    new_session()
    return gr.update(value=get_latest_scores_md())

with gr.Blocks(css="#modal_text .label-wrap { display: none !important; }") as demo:
    gr.HTML("""
        <style>
            #legit-btn button, #scam-btn button {
                height: 60px !important;
                font-size: 18px !important;
                font-weight: bold !important;
                min-width: 140px !important;
                max-width: 180px !important;
            }
            #new-session-btn button, #resume-session-btn button {
                height: 60px !important;
                font-size: 18px !important;
                font-weight: bold !important;
                min-width: 140px !important;
                max-width: 180px !important;
            }
            /* Modal styles */
            #modal_container {
                position: fixed;
                top: 0;
                left: 0;
                width: 100%;
                height: 100%;
                background: rgba(0, 0, 0, 0.6);
                z-index: 100;
                display: flex;
                align-items: center;
                justify-content: center;
            }
            #modal_box {
                background: white;
                padding: 24px;
                border-radius: 8px;
                width: 90%;
                max-width: 400px;
                text-align: center;
                box-shadow: 0 4px 6px -1px rgb(0 0 0 / 0.1), 0 2px 4px -2px rgb(0 0 0 / 0.1);
            }
            #modal_box p {
                font-size: 1.5rem;
                font-weight: 600;
                margin-bottom: 1.25rem;
            }
        </style>
    """)

    gr.Markdown("## SAFESCAM - Scam Call Simulation")

    state = gr.State([])
    persona_state = gr.State(random_persona)
    current_category_state = gr.State(category)
    with gr.Row():
        new_session_btn = gr.Button("New Session", variant="primary", elem_id="new-session-btn")
        resume_session_btn = gr.Button("Load From Previous Session", variant="secondary", elem_id="resume-session-btn")

    with gr.Column(visible=False, elem_id="modal_container") as modal_container:
        with gr.Column(elem_id="modal_box"):
            modal_text = gr.Markdown("", elem_id="modal_text")
            debrief_text = gr.Markdown("Debrief goes here", elem_id="modal_debrief")
            modal_ok_btn = gr.Button("Close", variant="primary")

    # --- MAIN INTERFACE ROW: persona left, chat center, score right ---
    with gr.Row():
        with gr.Column(scale=1):
            persona_md = gr.Markdown(format_persona_md(random_persona), label="Current Persona")
        with gr.Column(scale=2):
            chatbot = gr.Chatbot(label="Conversation")
            mic_input = gr.Microphone(label="Click \"Record\" to speak, then \"Stop\" when you're done speaking.", type="filepath")
            user_input = gr.Textbox(label="(Type here if you don't want to speak, press enter to send)")
            audio_output = gr.Audio(label="Scammer Voice", autoplay=True, type="filepath")
            notification = gr.Markdown("", visible=False, elem_id="response_notification")

            user_input.submit(fn=converse,
                              inputs=[user_input, state],
                              outputs=[chatbot, state, audio_output, notification])

            mic_input.change(fn=transcribe_and_converse,
                             inputs=[mic_input, state],
                             outputs=[chatbot, state, audio_output, mic_input])

            with gr.Row():
                legitimate_btn = gr.Button("Legitimate", variant="secondary", elem_id="legit-btn")
                scam_btn = gr.Button("SCAM", variant="stop", elem_id="scam-btn")
        with gr.Column(scale=1):
            score_md = gr.Markdown(get_latest_scores_md(), elem_id="score_md")

    # Handler Functions for Modal and Resetting 
    def get_debrief_from_langsmith(category):
        # Read transcript from file
        try:
            with open("transcript.txt", "r", encoding="utf-8") as f:
                transcript = f.read()
        except Exception:
            transcript = ""
        # Pull the "debrief" prompt and invoke it
        try:
            debrief_prompt = client.pull_prompt("debrief", include_model=True)
            result = debrief_prompt.invoke({"legitimacy": category, "transcript": transcript})
            return result.content if hasattr(result, "content") else str(result)
        except Exception as e:
            return f"[Debrief fetch failed]: {e}"

    def show_scam_modal(current_category):
        """Show modal for SCAM button, with dynamic debrief and scoring."""
        is_correct = (current_category == "scams")
        update_score(is_correct)
        if is_correct:
            modal_message = "**Correct!\nThis is a scam.**"
        else:
            modal_message = "**Not quite...\nThis is not a scam.**"
        debrief = get_debrief_from_langsmith(current_category)
        debrief = debrief.replace("•", "\n•")
        # Update score display as well
        return (
            gr.update(value=modal_message, visible=True),
            gr.update(visible=True),
            gr.update(value=debrief),
            gr.update(value=get_latest_scores_md())
        )

    def show_legitimate_modal(current_category):
        """Show modal for LEGITIMATE button, with dynamic debrief and scoring."""
        is_correct = (current_category == "non_scams")
        update_score(is_correct)
        if is_correct:
            modal_message = "**Correct!\nThis is not a scam.**"
        else:
            modal_message = "**Not quite...\nThis is a scam.**"
        debrief = get_debrief_from_langsmith(current_category)
        debrief = debrief.replace("•", "\n•")
        # Update score display as well
        return (
            gr.update(value=modal_message, visible=True),
            gr.update(visible=True),
            gr.update(value=debrief),
            gr.update(value=get_latest_scores_md())
        )

    def hide_modal_and_reset():
        """Hides the modal, resets the chat interface, and re-randomizes the category (but NOT the persona)."""
        global category, prompt, scam_type, scenario, signs, call_type, role
        category = random.choice(["scams", "non_scams"])
        prompt, scam_type, scenario, signs, call_type, role = get_scenario_data(category)
        chat_history, chat_state, audio = end_call()
        return {
            modal_container: gr.update(visible=False),
            chatbot: chat_history,
            state: chat_state,
            audio_output: audio,
            modal_text: gr.update(value=""),
            debrief_text: gr.update(value="Debrief goes here"),
            current_category_state: category,
            score_md: gr.update(value=get_latest_scores_md())
            # persona_state and persona_md are intentionally NOT updated here
        }

    def new_session_and_update_score():
        new_session()
        return gr.update(value=get_latest_scores_md())

    #  Click Event Wiring 
    # When SCAM is clicked, show the modal with dynamic text.
    scam_btn.click(
        fn=show_scam_modal,
        inputs=[current_category_state],
        outputs=[modal_text, modal_container, debrief_text, score_md]
    )

    # When LEGITIMATE is clicked, show the modal with dynamic text.
    legitimate_btn.click(
        fn=show_legitimate_modal,
        inputs=[current_category_state],
        outputs=[modal_text, modal_container, debrief_text, score_md]
    )

    modal_ok_btn.click(
        fn=hide_modal_and_reset,
        inputs=None,
        outputs=[
            modal_container,
            chatbot,
            state,
            audio_output,
            modal_text,
            debrief_text,
            current_category_state,
            score_md
            # persona_state,
            # persona_md
        ]
    )

    new_session_btn.click(
        fn=new_session_and_update_score,
        inputs=None,
        outputs=[score_md],
        js="window.location.reload();"
    )

    with gr.Row():
        with gr.Column(scale=1):
            # persona_state = gr.State(random_persona)
            # persona_md = gr.Markdown(format_persona_md(random_persona), label="Current Persona")
            pass
        with gr.Column(scale=2):
            pass  # Placeholder for future content
        with gr.Column(scale=1):
            pass  # Placeholder for future content


if __name__ == "__main__":
    demo.launch()