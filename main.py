# --- PILLOW COMPATIBILITY HOTFIX ---
import PIL.Image
if not hasattr(PIL.Image, 'ANTIALIAS'):
    PIL.Image.ANTIALIAS = PIL.Image.LANCZOS
# -----------------------------------

import nltk
nltk.download('punkt')
nltk.download('punkt_tab')
import numpy as np

# --- TENSORFLOW COMPATIBILITY HOTFIX ---
import tensorflow as tf
import tensorflow.python.util as tf_util
try:
    from tensorflow.python.util import nest
    # Map the old 'is_sequence' (removed from TensorFlow, still imported by tflearn) to the modern
    # equivalent. TensorFlow 2.15, the version this project pins, calls it tf.nest.is_nested.
    if not hasattr(nest, 'is_sequence'):
        for _name in ('is_nested', 'is_nested_iterable', 'is_structure'):
            if hasattr(tf.nest, _name):
                nest.is_sequence = getattr(tf.nest, _name)
                break
        else:
            raise ImportError("tflearn needs tensorflow.python.util.nest.is_sequence, and this TensorFlow "
                              "has no replacement for it; install tensorflow==2.15.0")
except ImportError as e:
    if 'tflearn needs' in str(e):
        raise  # say clearly why tflearn can't load, instead of failing later on an obscure import
    pass

# Patch for NumPy 2.x compatibility
if not hasattr(np, "object"):
    np.object = object
if not hasattr(np, "bool"):
    np.bool = bool
# ---------------------------------------------------

import tflearn
import random
import json
import pickle
import os
import datetime
from nltk.stem.lancaster import LancasterStemmer

# --- TENSORFLOW 2.x COMPATIBILITY ---
import tensorflow.compat.v1 as tf_v1
tf_v1.disable_v2_behavior()

stemmer = LancasterStemmer()
nltk.download('punkt')

# --- CONFIGURATION ---
DATA_PATH = 'data/basic_ecom.json'
PICKLE_PATH = 'data_processed.pickle'
MODEL_PATH = 'model.tflearn'
LOG_PATH = 'market_intelligence.csv'

def log_query(query, tag, confidence, frame):
    """Saves every interaction to build data for SME partners."""
    file_exists = os.path.isfile(LOG_PATH)
    with open(LOG_PATH, "a", encoding="utf-8") as f:
        if not file_exists:
            f.write("Timestamp, Query, Predicted_Tag, Confidence, Figma_Frame\n")
        timestamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        f.write(f"{timestamp}, {query.replace(',', '')}, {tag}, {confidence:.2f}, {frame}\n")

def prepare_and_train():
    print("Pre-processing data for Second Story Collection...")
    with open(DATA_PATH) as file:
        data = json.load(file)

    words = []
    labels = []
    docs_x = []
    docs_y = []

    for intent in data['users']:
        for pattern in intent['patterns']:
            wrds = nltk.word_tokenize(pattern)
            words.extend(wrds)
            docs_x.append(wrds)
            docs_y.append(intent['tag'])
        if intent['tag'] not in labels:
            labels.append(intent['tag'])

    words = [stemmer.stem(w.lower()) for w in words if w != "?"]
    words = sorted(list(set(words)))
    labels = sorted(labels)

    with open(PICKLE_PATH, "wb") as f:
        pickle.dump((words, labels, data), f)

    training = []
    output = []
    out_empty = [0 for _ in range(len(labels))]

    for x, doc in enumerate(docs_x):
        bag = []
        wrds = [stemmer.stem(w.lower()) for w in doc]
        for w in words:
            bag.append(1) if w in wrds else bag.append(0)
        output_row = out_empty[:]
        output_row[labels.index(docs_y[x])] = 1
        training.append(bag)
        output.append(output_row)

    training = np.array(training)
    output = np.array(output)

    tf_v1.reset_default_graph()
    net = tflearn.input_data(shape=[None, len(training[0])])
    net = tflearn.fully_connected(net, 16)
    net = tflearn.fully_connected(net, 16)
    net = tflearn.fully_connected(net, len(output[0]), activation="softmax")
    net = tflearn.regression(net)

    model = tflearn.DNN(net)
    model.fit(training, output, n_epoch=1000, batch_size=8, show_metric=True)
    model.save(MODEL_PATH)
    return model, words, labels, data

def load_existing_model():
    with open(PICKLE_PATH, "rb") as f:
        words, labels, data = pickle.load(f)
    
    tf_v1.reset_default_graph()
    net = tflearn.input_data(shape=[None, len(words)])
    net = tflearn.fully_connected(net, 16)
    net = tflearn.fully_connected(net, 16)
    net = tflearn.fully_connected(net, len(labels), activation="softmax")
    net = tflearn.regression(net)
    
    model = tflearn.DNN(net)
    model.load(MODEL_PATH)
    return model, words, labels, data

# Initialization
if not os.path.exists(PICKLE_PATH):
    model, words, labels, data = prepare_and_train()
else:
    model, words, labels, data = load_existing_model()

def get_response(inp, frame_id="01_Home", product_meta=None):
    bag = [0] * len(words)
    s_words = [stemmer.stem(w.lower()) for w in nltk.word_tokenize(inp)]
    for se in s_words:
        for i, w in enumerate(words):
            if w == se: bag[i] = 1

    results = model.predict([np.array(bag)])[0]
    results_index = np.argmax(results)
    tag = labels[results_index]
    confidence = results[results_index]

    # Log the interaction
    log_query(inp, tag, confidence, frame_id)

    if confidence < 0.75:
        return "I want to be 100% accurate. Let me connect you to our Woodstock team on WhatsApp: https://wa.me/YOURNUMBER"

    # Dynamic Frame Logic
    if product_meta and tag == "grading_system" and frame_id == "03_Product":
        return f"This {product_meta['name']} is Grade {product_meta['grade']}. It's sanitized, tested, and ready for a second story!"

    for tg in data["users"]:
        if tg['tag'] == tag:
            return random.choice(tg['responses'])

if __name__ == "__main__":
    print("Second Story Logic Engine is Live.")