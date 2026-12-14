(ns hongchuang.askdata.graphmine-initial-test
  "图谱默认预览的空结果和过期响应校验。"
  (:require [cljs.test :refer [deftest is testing]]
            [hongchuang.askdata.graphmine :as gm]
            [re-frame.core :as rf]
            [re-frame.db :as rf-db]))

(deftest initial-preview-state
  (let [before @rf-db/app-db
        root {:id "n1" :name "样本"}
        response {:nodes [root] :edges [] :root root}]
    (try
      (reset! rf-db/app-db {:graphmine {:source "kg" :initial-request "new" :initial-loading? true}})
      (testing "旧数据源的响应不会覆盖当前页面"
        (rf/dispatch-sync [::gm/initial-graph-loaded "old" "old" response])
        (is (nil? (get-in @rf-db/app-db [:graphmine :graph]))))
      (testing "当前请求展示真实节点"
        (rf/dispatch-sync [::gm/initial-graph-loaded "kg" "new" response])
        (is (= [root] (get-in @rf-db/app-db [:graphmine :graph :nodes])))
        (is (true? (get-in @rf-db/app-db [:graphmine :initial-preview?])))
        (is (false? (get-in @rf-db/app-db [:graphmine :initial-loading?]))))
      (testing "用户切换模式后，迟到的预览响应不会覆盖操作"
        (rf/dispatch-sync [::gm/set-mode "path"])
        (rf/dispatch-sync [::gm/initial-graph-loaded "kg" "new" {:nodes [{:id "stale"}]}])
        (is (= [root] (get-in @rf-db/app-db [:graphmine :graph :nodes])))
        (is (= "path" (get-in @rf-db/app-db [:graphmine :mode]))))
      (testing "空数据源显示空结果并结束加载"
        (swap! rf-db/app-db assoc :graphmine {:source "empty" :initial-request "e" :initial-loading? true})
        (rf/dispatch-sync [::gm/initial-search-loaded "empty" "e" {:items []}])
        (is (true? (get-in @rf-db/app-db [:graphmine :initial-empty?])))
        (is (false? (get-in @rf-db/app-db [:graphmine :initial-loading?]))))
      (finally (reset! rf-db/app-db before)))))
