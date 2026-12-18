import threading
from concurrent.futures import ThreadPoolExecutor

import streamlit as st


@st.cache_resource
def held():
    ex = ThreadPoolExecutor(max_workers=1, thread_name_prefix="cb-open")
    gate = threading.Event()  # nunca se libera: como un Cluster.shutdown() colgado
    ex.submit(gate.wait)
    open("<scratch>/held.marker", "w").write("held")
    return ex


held()
st.write("retenido")
