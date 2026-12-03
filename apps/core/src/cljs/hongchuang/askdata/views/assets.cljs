(ns hongchuang.askdata.views.assets
  (:require [clojure.string :as str]
            [hongchuang.askdata.ui :as ui]
            [hongchuang.askdata.views.lineage :as lineage]
            [re-frame.core :as rf]
            [reagent.core :as r]))

(rf/reg-event-fx
 ::load
 (fn [{:keys [db]} _]
   (let [request-id (str (random-uuid))]
     {:db (assoc db :assets {:request-id request-id :loading? true})
      :http {:url "/assets" :on-ok [::loaded request-id] :on-err [::failed request-id]}})))

(rf/reg-event-db
 ::loaded
 (fn [db [_ id response]]
   (if (= id (get-in db [:assets :request-id]))
     (assoc db :assets {:items (:items response)}) db)))

(rf/reg-event-db
 ::failed
 (fn [db [_ id err]]
   (if (= id (get-in db [:assets :request-id]))
     (assoc db :assets {:error (or (get-in err [:error :message]) "目录读取失败")}) db)))

(rf/reg-sub ::state (fn [db _] (:assets db)))

(def kinds ["数据源" "物理表" "数据集" "逻辑视图" "已发布 API" "原始文档" "治理编排"])

(defn page []
  (r/with-let [query (r/atom "") kind (r/atom nil)]
    (let [{:keys [items loading? error]} @(rf/subscribe [::state])
          needle (str/lower-case (str/trim @query))
          visible (filterv (fn [{:keys [category name identifier source description]}]
                             (and (or (nil? @kind) (= @kind category))
                                  (str/includes? (str/lower-case (str/join " " [name identifier source description]))
                                                 needle))) items)]
      [:div
       [:h2 "资产目录"]
       [:> ui/Space {:wrap true :style {:marginBottom 16}}
        [:> ui/Input {:aria-label "搜索资产" :allowClear true :value @query :style {:width 310}
                      :placeholder "搜索资产名称、标识或来源"
                      :onChange #(reset! query (.. % -target -value))}]
        [:> ui/Select {:aria-label "资产类型" :allowClear true :placeholder "全部类型"
                       :style {:width 148} :value @kind :options (clj->js (map #(hash-map :label % :value %) kinds))
                       :onChange #(reset! kind %)}]
        [:> ui/Button {:onClick #(rf/dispatch [::load])} "刷新"]
        (when items [:span (str (count visible) " 项资产")])]
       (when error [:> ui/Alert {:type "error" :showIcon true :title error}])
       [:> ui/Table
        {:rowKey "key" :loading (boolean loading?) :size "small" :scroll #js {:x 780}
         :dataSource (clj->js visible)
         :pagination {:pageSize 12 :showSizeChanger false :hideOnSinglePage true}
         :columns (clj->js [{:title "类型" :dataIndex "category" :width 108}
                            {:title "资产名称" :dataIndex "name"
                             :render (fn [label row]
                                       (if-let [id (aget row "document_id")]
                                         (ui/el [:div label
                                                 [:div [:a {:href (str "/api/v1/parse/documents/" id "/original")
                                                            :title (str "SHA-256 " (aget row "checksum"))} "下载原件"]
                                                  (when (aget row "has_excerpt")
                                                    [:a {:href (str "/api/v1/parse/documents/" id "/excerpt")
                                                         :style {:marginLeft 10} :target "_blank" :rel "noopener"}
                                                     "原文摘录"])]])
                                         (case (aget row "category")
                                           "治理编排" (ui/el [:a {:href (str "#/pipelines/" (last (str/split (aget row "key") #"/")))} label])
                                           "已发布 API" (ui/el [:div label [:div [:a {:href (str "/api/v1/published/"
                                                                                         (last (str/split (aget row "identifier") #"/")) "/docs")}
                                                                                 "业务账号调试"]]])
                                           label)))}
                            {:title "标识 / 调用地址" :dataIndex "identifier"}
                            {:title "来源" :dataIndex "source"}
                            {:title "用途 / 调用方式" :dataIndex "description"}
                            {:title "负责人 / 版本" :width 130
                             :render (fn [_ row] (str/join " · " (remove nil? [(aget row "steward") (aget row "edition")])))}
                            {:title "追溯" :width 90
                             :render (fn [_ row]
                                       (when-let [kind (get {"原始文档" "document" "物理表" "table" "治理编排" "pipeline"
                                                             "逻辑视图" "view" "已发布 API" "api"} (aget row "category"))]
                                         (ui/el [:a {:href (lineage/href kind (or (aget row "lineage_id") (last (str/split (aget row "key") #"/"))))}
                                                 "上下游"])))}])}]
       (when (some #(= "已发布 API" (:category %)) visible)
         [:a {:href "/api/open/docs" :target "_blank" :rel "noopener"} "查看 API 调用文档"])])))
