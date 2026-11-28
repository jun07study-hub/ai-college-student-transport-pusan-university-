import streamlit as st
from student_extras import render_sidebar
st.set_page_config(page_title='PNU Smart Commute',page_icon='🎓',layout='wide')
page = st.navigation([st.Page('student.py',title='대학생 맞춤 통학',icon='🎓',default=True),st.Page('general_bus.py',title='일반 버스 경로 검색',icon='🚌')])
render_sidebar()
page.run()
