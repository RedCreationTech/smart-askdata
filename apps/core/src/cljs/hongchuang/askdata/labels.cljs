(ns hongchuang.askdata.labels
  "中文名称建议 (01 §4): 名称不含汉字的数据集/维度 → 大模型给出中文名称 → 建模师确认后批量写回工作区草稿。
  从 “数据集与关系” 页 (全部英文名称) 或生成草稿的结果对话框 (只看本次生成的对象) 打开。"
  (:require
   [clojure.string :as str]
   [re-frame.core :as rf]))

(defn needs-label?
  "名称里没有汉字 (多半直接用了英文表名/列名)。"
  [label]
  (not (re-find #"[一-鿿]" (str label))))

(defn- err-msg [e]
  (if (= "llm.unavailable" (get-in e [:error :code]))
    "没有配置大模型, 无法生成中文名称建议。可以在数据集页直接修改名称。"
    (or (get-in e [:error :message]) "请求失败")))

(rf/reg-event-fx
 ::open
 (fn [{:keys [db]} [_ refs]]
   {:db (assoc db :labels {:open? true :loading? true :refs refs})
    :http {:method "POST" :url "/semantic/labels-suggest" :body (if (seq refs) {:refs (vec refs)} {})
           :on-ok [::loaded] :on-err [::failed]}}))

(rf/reg-event-db
 ::loaded
 (fn [db [_ {:keys [items model]}]]
   (update db :labels assoc :loading? false :items items :model model :edits {}
           ;; 模型看不出含义的 (没有建议) 默认不勾选
           :checked (vec (keep #(when (:suggested %) (:ref %)) items)))))

(rf/reg-event-db ::failed (fn [db [_ e]] (update db :labels assoc :loading? false :error (err-msg e))))
(rf/reg-event-db ::close (fn [db _] (assoc db :labels {:open? false})))
(rf/reg-event-db ::check (fn [db [_ refs]] (assoc-in db [:labels :checked] (vec refs))))

(rf/reg-event-db
 ::edit
 (fn [db [_ ref v]]
   (cond-> (assoc-in db [:labels :edits ref] v)
     ;; 手工填了名称就一并勾选
     (not (str/blank? v)) (update-in [:labels :checked] #(vec (distinct (conj (vec %) ref)))))))

(defn chosen
  "要写回的 [{:ref :label}]: 勾选的对象, 名称取手工修改的, 否则取建议; 名称为空的不写。"
  [{:keys [items checked edits]}]
  (let [on (set checked)]
    (vec (for [{:keys [ref suggested]} items
               :when (on ref)
               :let [l (str/trim (str (get edits ref suggested)))]
               :when (not (str/blank? l))]
           {:ref ref :label l}))))

(rf/reg-event-fx
 ::apply
 (fn [{:keys [db]} _]
   (let [items (chosen (:labels db))]
     (if (empty? items)
       {:toast [:warning "没有选中要修改的名称"]}
       {:db (assoc-in db [:labels :saving?] true)
        :http {:method "POST" :url "/semantic/labels-apply" :body {:items items}
               :on-ok [::applied items] :on-err [::apply-failed]}}))))

(rf/reg-event-fx
 ::applied
 (fn [{:keys [db]} [_ items {:keys [updated]}]]
   (let [new-label (into {} (map (juxt :ref :label)) items)]
     {:db (-> db
              (assoc :labels {:open? false})
              (update :model dissoc :meta)
              ;; 生成草稿的结果对话框里显示的名称同步更新
              (update-in [:sources :detail :result :created]
                         (fn [cs] (when cs (mapv #(if-let [l (new-label (:ref %))] (assoc % :label l) %) cs)))))
      :toast [:success (str "已修改 " updated " 个名称 (草稿, 发布后生效)")]
      :fx [[:dispatch [:hongchuang.askdata.datasets/load]]]})))

(rf/reg-event-fx
 ::apply-failed
 (fn [{:keys [db]} [_ e]]
   {:db (assoc-in db [:labels :saving?] false) :toast [:error (err-msg e)]}))

(rf/reg-sub ::state (fn [db _] (:labels db)))
