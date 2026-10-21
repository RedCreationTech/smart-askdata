(ns hongchuang.askdata.web.formats-test
  "请求体大小: 知识库上传把文件以 base64 放在 JSON 里, 20 MB 文件约 2700 万字符。"
  (:require
   [clojure.test :refer [deftest is testing]]
   [clojure.string :as str]
   [hongchuang.askdata.web.middleware.formats :as formats]
   [muuntaja.core :as m]))

(deftest large-json-string
  (testing "2700 万字符的字符串能解析 (Jackson 默认上限 2000 万)"
    (let [s (str/join (repeat 27000000 "A"))
          body (str "{\"file_name\":\"a.txt\",\"content_base64\":\"" s "\"}")
          decoded (m/decode formats/instance "application/json" body)]
      (is (= 27000000 (count (:content_base64 decoded)))))))

(deftest server-accepts-large-bodies
  (testing "HTTP 服务的请求体上限不低于 32 MB (Undertow 默认只有 2 MB)"
    (let [cfg (-> (slurp (clojure.java.io/resource "system.edn")) (str/split-lines))]
      (is (some #(re-find #":max-entity-size\s+33554432" %) cfg)))))
