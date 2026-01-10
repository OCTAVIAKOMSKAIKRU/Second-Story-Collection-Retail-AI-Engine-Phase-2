from flask import Flask, request, jsonify
from flask_cors import CORS
import main 

app = Flask(__name__)
CORS(app)

@app.route("/chat", methods=["POST"])
def chat_v2():
    try:
        data = request.json
        print(f"--- Incoming Request: {data} ---") # Debug log
        
        user_msg = data.get("message")
        current_frame = data.get("frame", "01_Home")
        product_meta = data.get("product", None) 

        if not user_msg:
            return jsonify({"status": "error", "message": "No message"}), 400

        # Call the logic engine
        bot_reply = main.get_response(user_msg, current_frame, product_meta)
        
        print(f"--- Bot Response: {bot_reply} ---") # Debug log

        return jsonify({
            "status": "success",
            "reply": bot_reply,
            "context_echo": current_frame
        })

    except Exception as e:
        print(f"!!! SERVER ERROR: {str(e)} !!!")
        return jsonify({"status": "error", "message": str(e)}), 500

if __name__ == "__main__":
    # Ensure this matches the BASE_URL in your test script
    app.run(host="127.0.0.1", port=5000, debug=False)