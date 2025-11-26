import pandas as pd
import numpy as np
import io

def redistribute_smart(group_df, target_total, product, tier):
    """
    ПРАВИЛЬНАЯ логика перераспределения:
    - У кого выполнение ВЫСОКОЕ (прогноз > план) → УВЕЛИЧИВАЕМ план
    - У кого выполнение НИЗКОЕ (прогноз < план) → УМЕНЬШАЕМ план
    - У кого есть прогноз, но нет плана → МОГУТ ПОЛУЧИТЬ ПЛАН
    """
    df = group_df.copy()
    n_clients = len(df)
    n_subtiers = df['crm.subtier'].nunique()
    
    # Один клиент
    if n_clients == 1:
        df['Новый_план'] = target_total
        return df
    
    # Заменяем NaN в Plan_in_mln на 0 для корректных расчетов
    df['Plan_in_mln'] = df['Plan_in_mln'].fillna(0)
    
    # ПРАВИЛЬНОЕ разделение:
    winners = df[(df['Выполнение прогноз'] > 1.0) & (df['Plan_in_mln'] > 0)].copy()
    losers = df[(df['Выполнение прогноз'] < 1.0) & (df['Plan_in_mln'] > 0)].copy()
    equals = df[(df['Выполнение прогноз'] == 1.0) & (df['Plan_in_mln'] > 0)].copy()
    potential_winners = df[(df['Выполнение прогноз'] > 1.0) & (df['Plan_in_mln'] == 0)].copy()
    
    n_winners = len(winners)
    n_losers = len(losers)
    n_potential = len(potential_winners)
    
    # Объединяем всех потенциальных получателей
    all_winners = pd.concat([winners, potential_winners], ignore_index=True) if len(potential_winners) > 0 else winners
    n_all_winners = len(all_winners)
    
    # Если нет возможности перераспределения
    if n_all_winners == 0 or (n_losers == 0 and n_potential == 0):
        current_sum = df['Plan_in_mln'].sum()
        if current_sum > 0:
            df['Новый_план'] = (df['Plan_in_mln'] / current_sum) * target_total
        else:
            df['Новый_план'] = target_total / n_clients
        
        remainder = target_total - df['Новый_план'].sum()
        if abs(remainder) > 1e-10:
            idx_max = df['Новый_план'].idxmax()
            df.loc[idx_max, 'Новый_план'] += remainder
        
        return df
    
    # РАСЧЕТ ВЕСОВ
    winners_copy = all_winners.copy()
    winners_copy['Перевыполнение_коэфф'] = (winners_copy['Выполнение прогноз'] - 1.0).clip(0, None)
    winners_copy['Вес'] = winners_copy['Перевыполнение_коэфф'] * winners_copy['Потенциал_комплекс']
    
    # Для клиентов без плана используем только потенциал и выполнение
    no_plan_mask = winners_copy['Plan_in_mln'] == 0
    if no_plan_mask.any():
        winners_copy.loc[no_plan_mask, 'Вес'] = (
            winners_copy.loc[no_plan_mask, 'Перевыполнение_коэфф'] * 
            winners_copy.loc[no_plan_mask, 'Потенциал_комплекс']
        )
    
    total_weight_winners = winners_copy['Вес'].sum()
    
    if total_weight_winners == 0:
        # Используем только потенциал
        winners_copy['Вес'] = winners_copy['Потенциал_комплекс']
        total_weight_winners = winners_copy['Вес'].sum()
        
        if total_weight_winners == 0:
            # Используем степень перевыполнения
            winners_copy['Вес'] = winners_copy['Перевыполнение_коэфф']
            total_weight_winners = winners_copy['Вес'].sum()
            
            if total_weight_winners == 0:
                # Равномерно
                winners_copy['Вес'] = 1.0
                total_weight_winners = float(n_all_winners)
    
    # Для LOSERS (у кого забираем): вес = степень недовыполнения
    losers_copy = losers.copy()
    losers_copy['Недовыполнение_коэфф'] = (1.0 - losers_copy['Выполнение прогноз']).clip(0, 1)
    losers_copy['Вес_снижения'] = losers_copy['Недовыполнение_коэфф'] * losers_copy['Plan_in_mln']
    
    total_weight_losers = losers_copy['Вес_снижения'].sum()
    
    if total_weight_losers == 0:
        losers_copy['Вес_снижения'] = losers_copy['Plan_in_mln']
        total_weight_losers = losers_copy['Вес_снижения'].sum()
    
    # РАСЧЕТ СУММЫ ПЕРЕРАСПРЕДЕЛЕНИЯ
    max_change_pct = 0.35  # До 35% изменения
    
    # Доступная сумма от LOSERS (у кого забираем)
    available_from_losers = (losers_copy['Plan_in_mln'] * max_change_pct).sum()
    
    # Необходимая сумма для WINNERS (кому даем)
    needed_for_winners = (winners_copy[winners_copy['Plan_in_mln'] > 0]['Plan_in_mln'] * max_change_pct).sum()
    
    # Добавляем потенциальную потребность для клиентов без плана
    if n_potential > 0:
        avg_plan_for_potential = target_total / n_clients  # Простая оценка
        needed_for_winners += (n_potential * avg_plan_for_potential * 0.5)  # 50% от среднего
    
    # Усиление: если у winners очень высокое выполнение
    avg_winners_excess = (winners_copy['Выполнение прогноз'] - 1.0).mean() if n_all_winners > 0 else 0
    if avg_winners_excess > 0.3:  # Если в среднем перевыполняют больше 30%
        boost_factor = 1.3
        needed_for_winners = needed_for_winners * boost_factor
    
    # Итоговая сумма перераспределения
    redistribution_amount = min(available_from_losers, needed_for_winners)
    
    # Минимальный порог
    min_redist = target_total * 0.08  # Минимум 8%
    if redistribution_amount < min_redist and available_from_losers >= min_redist:
        redistribution_amount = min_redist
    
    # ПРИМЕНЯЕМ ПЕРЕРАСПРЕДЕЛЕНИЕ
    df['Новый_план'] = df['Plan_in_mln'].copy()
    
    if redistribution_amount > 0:
        # ЗАБИРАЕМ у LOSERS (недовыполняющих)
        if total_weight_losers > 0:
            for idx in losers_copy.index:
                proportion = losers_copy.loc[idx, 'Вес_снижения'] / total_weight_losers
                reduction = proportion * redistribution_amount
                
                new_plan = df.loc[idx, 'Plan_in_mln'] - reduction
                min_allowed = df.loc[idx, 'Plan_in_mln'] * (1 - max_change_pct)
                
                df.loc[idx, 'Новый_план'] = max(new_plan, min_allowed)
        
        # ДАЕМ WINNERS (перевыполняющим с высоким потенциалом) + POTENTIAL_WINNERS
        for idx in winners_copy.index:
            weight = winners_copy.loc[idx, 'Вес']
            addition = (weight / total_weight_winners) * redistribution_amount
            
            current_plan = df.loc[idx, 'Plan_in_mln']
            new_plan = current_plan + addition
            
            # Для клиентов без плана устанавливаем новый план
            if current_plan == 0:
                df.loc[idx, 'Новый_план'] = new_plan
            else:
                # Для клиентов с планом ограничиваем увеличение
                max_allowed = current_plan * (1 + max_change_pct)
                df.loc[idx, 'Новый_план'] = min(new_plan, max_allowed)
    
    # КРИТИЧЕСКАЯ КОРРЕКТИРОВКА
    current_sum = df['Новый_план'].sum()
    difference = target_total - current_sum
    
    if abs(difference) > 1e-10:
        idx_max = df['Новый_план'].idxmax()
        df.loc[idx_max, 'Новый_план'] += difference
    
    return df

def process_plan_data(data):
    """Основная функция обработки данных"""
    
    # Подготовка метрик
    data_work = data.copy()
    
    # Заполняем пропуски
    data_work['ecom потенциалы тотал'] = data_work['ecom потенциалы тотал'].fillna(0)
    data_work['Динместа потенциалы среднее'] = data_work['Динместа потенциалы среднее'].fillna(0)
    data_work['Выполнение прогноз'] = data_work['Выполнение прогноз'].fillna(1.0)
    
    # УЛУЧШЕННЫЕ МЕТРИКИ
    data_work['Факт_прогноз'] = data_work['Plan_in_mln'] * data_work['Выполнение прогноз']
    data_work['Отклонение_млн'] = data_work['Факт_прогноз'] - data_work['Plan_in_mln']
    data_work['Отклонение_%'] = ((data_work['Выполнение прогноз'] - 1.0) * 100).round(2)
    data_work['Потенциал_средний'] = (data_work['ecom потенциалы тотал'] + data_work['Динместа потенциалы среднее']) / 2
    data_work['Потенциал_макс'] = data_work[['ecom потенциалы тотал', 'Динместа потенциалы среднее']].max(axis=1)
    data_work['Потенциал_комплекс'] = (
        data_work['ecom потенциалы тотал'] * 0.6 + 
        data_work['Динместа потенциалы среднее'] * 0.4
    )
    data_work['Категория'] = 'Норма'
    data_work.loc[data_work['Выполнение прогноз'] > 1.0, 'Категория'] = 'Перевыполнение'
    data_work.loc[data_work['Выполнение прогноз'] < 1.0, 'Категория'] = 'Недовыполнение'
    data_work['Степень_отклонения'] = abs(data_work['Выполнение прогноз'] - 1.0)
    
    # ФИКСАЦИЯ ТОТАЛОВ ПО (PRODUCT × TIER)
    FIXED_TOTALS = {}
    for product in sorted(data['product'].unique()):
        for tier in sorted(data['crm.tier'].unique()):
            mask = (data['product'] == product) & (data['crm.tier'] == tier)
            group_data = data[mask]
            
            if len(group_data) > 0:
                total = group_data['Plan_in_mln'].sum()
                FIXED_TOTALS[(product, tier)] = total
    
    # ПРИМЕНЯЕМ ПЕРЕРАСПРЕДЕЛЕНИЕ
    results = []
    for (product, tier), target_total in sorted(FIXED_TOTALS.items()):
        mask = (data_work['product'] == product) & (data_work['crm.tier'] == tier)
        group = data_work[mask].copy().reset_index(drop=True)
        
        if len(group) == 0:
            continue
        
        redistributed = redistribute_smart(group, target_total, product, tier)
        results.append(redistributed)
    
    data_final = pd.concat(results, ignore_index=True)
    
    # Расчет изменений
    data_final['Изменение_плана'] = data_final['Новый_план'] - data_final['Plan_in_mln']
    data_final['Изменение_%'] = (data_final['Изменение_плана'] / data_final['Plan_in_mln'] * 100).round(2)
    
    return data_final

def save_to_excel(data_final):
    """Сохранение результатов в Excel"""
    output = io.BytesIO()
    
    with pd.ExcelWriter(output, engine='openpyxl') as writer:
        # Лист 1: Все данные
        output_cols = ['counterparty_id', 'product', 'crm.tier', 'crm.subtier',
                       'Plan_in_mln', 'Новый_план', 'Изменение_плана', 'Изменение_%',
                       'Выполнение прогноз', 'Отклонение_%',
                       'ecom потенциалы тотал', 'Динместа потенциалы среднее', 
                       'Потенциал_комплекс', 'Категория']
        
        available_cols = [c for c in output_cols if c in data_final.columns]
        
        data_final[available_cols].sort_values(
            ['product', 'crm.tier', 'Изменение_плана'],
            ascending=[True, True, False]
        ).to_excel(writer, sheet_name='Данные', index=False)
        
        # Лист 2: Pivot таблицы
        pivot_new = data_final.pivot_table(
            values='Новый_план',
            index='crm.tier',
            columns='product',
            aggfunc='sum',
            margins=True,
            margins_name='Total'
        )
        pivot_new.to_excel(writer, sheet_name='Pivot_Новый')
        
        # Лист 3: Топ увеличений
        top_cols = [c for c in ['counterparty_id', 'product', 'crm.tier', 'crm.subtier',
                                 'Plan_in_mln', 'Новый_план', 'Изменение_плана', 'Изменение_%',
                                 'Выполнение прогноз', 'Отклонение_%', 'Потенциал_комплекс',
                                 'Категория'] if c in data_final.columns]
        
        data_final.nlargest(100, 'Изменение_плана')[top_cols].to_excel(
            writer, sheet_name='Топ_увеличения', index=False
        )
        
        # Лист 4: Топ снижений
        data_final.nsmallest(100, 'Изменение_плана')[top_cols].to_excel(
            writer, sheet_name='Топ_снижения', index=False
        )
    
    output.seek(0)
    return output

