// 内置工具的中文名称。没有登记的工具直接显示原名。
const labels = {
  create_agent: '创建智能体', create_conversation: '派发子会话', bash: '执行命令', file: '读写文件',
  recall_skill: '召回技能', diff_editor: '协同修改文件', deploy: '部署网页或服务', inline_artifact: '展示产物',
  load_images: '查看图片', ask_user: '向用户提问', send_message: '给用户发消息', manage_memory: '管理长期记忆', delegate_agent: '请其他智能体参与',
  send_conversation_message: '给其他会话发消息', read_conversation: '查看其他会话',
  search_knowledge: '查找知识库', read_knowledge: '阅读知识库资料',
  cad_welding_path: '规划 CAD 焊缝', point_cloud_weld_seams: '提取点云焊缝', robot_simulate_trajectory: '仿真机械臂轨迹',
  camera_capture_2d: '拍摄 2D 图片', camera_capture_depth: '拍摄深度图', camera_capture_point_cloud: '采集点云',
  robot_get_current_pose: '读取机械臂位姿', robot_move_to: '移动机械臂到目标位姿', robot_move_by: '按增量移动机械臂',
  robot_move_seam: '让机械臂沿焊缝运动',
}

// 这些工具不能设置审批。前三个本来就要用户填写或确认内容，或者只是给用户发消息，机械臂真实运动每次都要确认。
// 和 agent_flow 里 approval_configurable 为 False 的工具一致。
export const FIXED_TOOLS = ['ask_user', 'send_message', 'create_agent', 'robot_move_to', 'robot_move_by', 'robot_move_seam']

export function toolLabel(name) { return labels[name] || name }

// 由系统决定是否提供的工具，不能分配给新智能体。和 agent_flow 的 MANAGED_TOOLS 一致。
export const MANAGED_TOOLS = ['ask_user', 'send_message', 'delegate_agent', 'load_images', 'manage_memory', 'create_agent', 'create_conversation',
  'send_conversation_message', 'read_conversation',
  'search_knowledge', 'read_knowledge']
