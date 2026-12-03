(ns hongchuang.askdata.graph
  "知识图谱页面的状态 (06 §3.5): 数据来源 (生效版本/工作区)、聚焦节点、展开深度、是否显示同义词。"
  (:require
   [re-frame.core :as rf]))

(def defaults {:source "release" :focus nil :depth 1 :terms? false})

(defn- query [{:keys [source focus depth terms?]}]
  (str "/semantic/graph?source=" source "&depth=" depth
       (when focus (str "&focus=" (js/encodeURIComponent focus)))
       (when terms? "&terms=true")))

(rf/reg-event-fx
 ::load
 (fn [{:keys [db]} _]
   (let [g (merge defaults (:graph db)) token (random-uuid)]
     {:db (assoc db :graph (assoc g :loading? true :pending token :error nil))
      :http {:url (query g) :on-ok [::loaded token] :on-err [::failed token]}})))

(rf/reg-event-db ::loaded
  (fn [db [_ token r]]
    (if (= token (get-in db [:graph :pending]))
      (update db :graph assoc :loading? false :pending nil :data r :error nil)
      db)))
(rf/reg-event-db ::failed
  (fn [db [_ token e]]
    (if (= token (get-in db [:graph :pending]))
      (update db :graph assoc :loading? false :pending nil :data nil :error (get-in e [:error :message] "加载失败"))
      db)))

(rf/reg-event-fx
 ::set
 (fn [{:keys [db]} [_ k v]]
   {:db (cond-> (assoc-in db [:graph k] v)
          (= k :focus) (assoc-in [:graph :selected] v))
    :dispatch [::load]}))

(rf/reg-event-db ::select (fn [db [_ id]] (assoc-in db [:graph :selected] id)))

(rf/reg-sub ::graph (fn [db _] (merge defaults (:graph db))))
