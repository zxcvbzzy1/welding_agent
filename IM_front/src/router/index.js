import { createRouter, createWebHistory } from 'vue-router'
import AppLayout from '@/layouts/AppLayout.vue'
import { useAuthStore } from '@/stores/auth'

const router = createRouter({
  history: createWebHistory(import.meta.env.BASE_URL),
  routes: [
    {
      path: '/login',
      name: 'login',
      component: () => import('@/views/auth/LoginView.vue'),
      meta: { public: true },
    },
    {
      path: '/register',
      name: 'register',
      component: () => import('@/views/auth/RegisterView.vue'),
      meta: { public: true },
    },
    {
      path: '/',
      component: AppLayout,
      // meta.sub 表示页面有二级边栏
      children: [
        { path: '', redirect: '/chat' },
        { path: 'chat', name: 'chat', meta: { sub: true }, component: () => import('@/views/ChatView.vue') },
        { path: 'knowledge/:baseId?', name: 'knowledge', meta: { sub: true }, component: () => import('@/views/KnowledgeView.vue') },
        { path: 'skills', name: 'skills', meta: { sub: true }, component: () => import('@/views/SkillsView.vue') },
        { path: 'tools', name: 'tools', meta: { sub: true }, component: () => import('@/views/ToolsView.vue') },
        { path: 'memory', name: 'memory', component: () => import('@/views/MemoryView.vue') },
        { path: 'camera', name: 'camera', component: () => import('@/views/CameraView.vue') },
        { path: 'robot', name: 'robot', component: () => import('@/views/RobotView.vue') },
        { path: 'performance', name: 'performance', component: () => import('@/views/PerformanceView.vue') },
      ],
    },
  ],
})

router.beforeEach((to) => {
  const auth = useAuthStore()
  if (!to.meta.public && !auth.isAuthenticated) {
    return { name: 'login', query: { redirect: to.fullPath } }
  }
  if (to.meta.public && auth.isAuthenticated) {
    return { name: 'chat' }
  }
  return true
})

export default router
