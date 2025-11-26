import streamlit as st
import pandas as pd
from redistribution_logic import process_plan_data, save_to_excel

st.set_page_config(page_title="Перераспределение планов", page_icon="📊", layout="wide")

st.title("📊 Приложение для перераспределения планов")

st.markdown(
    """
1. 📥 **Скачайте шаблон и подготовьте свой файл** (или используйте свой, важно — структура!)
2. ⬆️ **Загрузите ваш Excel-файл**
3. 🟢 **Нажмите “Запустить перераспределение”**
4. 💾 **Скачайте готовый результат**
"""
)

st.subheader("➡️ Скачать шаблон Excel")
with open("sample_template.xlsx", "rb") as file:
    st.download_button(
        label="💾 Скачать пример шаблона (Excel)",
        data=file,
        file_name="шаблон_перераспределения.xlsx",
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )

st.markdown("---")
st.header("Загрузка вашего файла:")
uploaded_file = st.file_uploader("Загрузите Excel-файл со своими планами", type=['xlsx'])

if uploaded_file is not None:
    try:
        data = pd.read_excel(uploaded_file, sheet_name=0)

        required_columns = [
            'counterparty_id', 'product', 'crm.tier', 'crm.subtier',
            'Plan_in_mln', 'ecom потенциалы тотал',
            'Динместа потенциалы среднее', 'Выполнение прогноз'
        ]
        missing = [col for col in required_columns if col not in data.columns]
        if missing:
            st.error(f"❌ В файле отсутствуют нужные столбцы: {missing}")
            st.stop()

        st.success(f"✅ Данных загружено: {len(data)} строк")
        st.subheader("Предпросмотр данных:")
        st.dataframe(data.head(15))

        if st.button("🚀 Запустить перераспределение", type="primary"):
            with st.spinner("Выполняется перераспределение..."):
                data_final = process_plan_data(data)
                excel_bytes = save_to_excel(data_final)
                st.success("✅ Перераспределение завершено!")

                # Небольшая статистика:
                n_up = (data_final['Изменение_плана'] > 0.01).sum()
                n_down = (data_final['Изменение_плана'] < -0.01).sum()
                n_stable = (abs(data_final['Изменение_плана']) <= 0.01).sum()
                c1, c2, c3 = st.columns(3)
                c1.metric("План ↑", n_up)
                c2.metric("План ↓", n_down)
                c3.metric("Без изменений", n_stable)

                st.subheader("Результаты (первые строки):")
                st.dataframe(data_final[['counterparty_id', 'product', 'crm.tier', 'Plan_in_mln', 'Новый_план', 'Изменение_плана', 'Изменение_%']].head(20))

                st.download_button(
                    "💾 Скачать результат (Excel)",
                    data=excel_bytes,
                    file_name="результаты_перераспределения.xlsx",
                    mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
                )
    except Exception as e:
        st.error(f"Ошибка: {e}")
else:
    st.info("⬆️ Загрузите Excel-файл со своими планами. Если не уверены в формате — скачайте шаблон выше.")

