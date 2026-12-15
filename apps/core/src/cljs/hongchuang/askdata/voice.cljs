(ns hongchuang.askdata.voice
  "浏览器语音输入 (Web Speech API): 中文连续听写、实时中间结果，句尾说“发送”可直接提交。"
  (:require [clojure.string :as str]))

(defn supported? []
  (boolean (and (exists? js/window)
                (or (.-SpeechRecognition js/window) (.-webkitSpeechRecognition js/window)))))

(defn error-text [code]
  (cond
    (#{"not-allowed" "service-not-allowed"} code) "未获得麦克风权限，请在浏览器地址栏允许麦克风访问后重试"
    (= code "no-speech") "没有听到声音，请靠近麦克风再试一次"
    (= code "network") "语音识别服务网络异常，可改用键盘输入或系统输入法语音"
    (= code "audio-capture") "未检测到可用麦克风设备"
    :else (str "语音识别未启动 (" code ")，可改用键盘输入")))

(defn- strip-send-command [text]
  (let [t (-> text str/trim (str/replace #"[。！!，,.\s]+$" ""))]
    (when (str/ends-with? t "发送")
      (let [q (-> (subs t 0 (- (count t) 2)) str/trim (str/replace #"[。！!，,.\s]+$" ""))]
        (when (seq q) q)))))

(defn start!
  "开始中文听写。回调:
     :on-change  fn [full-text]  本次会话累计文本 (含中间结果)
     :on-send    fn [question]   识别到句尾“发送”口令
     :on-end     fn []           识别结束
     :on-error   fn [code]       识别错误
   返回停止函数。"
  [{:keys [on-change on-send on-end on-error]}]
  (when-let [ctor (or (.-SpeechRecognition js/window) (.-webkitSpeechRecognition js/window))]
    (let [rec (new ctor)
          sent? (atom false)]
      (set! (.-lang rec) "zh-CN")
      (set! (.-continuous rec) true)
      (set! (.-interimResults rec) true)
      (set! (.-maxAlternatives rec) 1)
      (set! (.-onresult rec)
            (fn [e]
              (let [results (.-results e)
                    n (.-length results)
                    parts (map (fn [i]
                                 (let [r (aget results i)]
                                   {:final? (.-isFinal r) :text (.-transcript (aget r 0))}))
                               (range n))
                    final-text (->> parts (filter :final?) (map :text) str/join)
                    interim-text (->> parts (remove :final?) (map :text) str/join)]
                (on-change (str final-text interim-text))
                (when-let [q (and (not @sent?) (strip-send-command final-text))]
                  (reset! sent? true)
                  (.stop rec)
                  (on-send q)))))
      (set! (.-onerror rec) (fn [e] (on-error (or (.-error e) "unknown"))))
      (set! (.-onend rec) (fn [_] (on-end)))
      (.start rec)
      (fn stop! []
        (.stop rec)))))
