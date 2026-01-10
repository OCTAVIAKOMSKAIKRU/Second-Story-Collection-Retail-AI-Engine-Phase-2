import requests
import json

BASE_URL = "http://127.0.0.1:5000/chat"

def test_user_journey():
    print("--- SIMULATING SECOND STORY USER JOURNEY ---")

    # SCENARIO 1: User lands on Home Page (01_Home)
    print("\n[SCENARIO: 01_Home]")
    payload1 = {"message": "Hello!", "frame": "01_Home"}
    print(f"User says: {payload1['message']}")
    print("Bot says:", requests.post(BASE_URL, json=payload1).json()['reply'])

    # SCENARIO 2: User asks about Grading on a Product Page (03_Product)
    print("\n[SCENARIO: 03_Product - Samsung Microwave]")
    payload2 = {
        "message": "Is it scratched?", 
        "frame": "03_Product",
        "product": {"name": "Samsung Microwave", "grade": "B"}
    }
    print(f"User says: {payload2['message']}")
    print("Bot says:", requests.post(BASE_URL, json=payload2).json()['reply'])

    # SCENARIO 3: User asks about Shipping at Checkout (05_Checkout)
    print("\n[SCENARIO: 05_Checkout]")
    payload3 = {"message": "How long is shipping?", "frame": "05_Checkout"}
    print(f"User says: {payload3['message']}")
    print("Bot says:", requests.post(BASE_URL, json=payload3).json()['reply'])

    # SCENARIO 4: The WhatsApp Handoff (Low Confidence)
    print("\n[SCENARIO: Unknown Query]")
    payload4 = {"message": "Do you sell car tires?", "frame": "01_Home"}
    print(f"User says: {payload4['message']}")
    print("Bot says:", requests.post(BASE_URL, json=payload4).json()['reply'])

if __name__ == "__main__":
    test_user_journey()