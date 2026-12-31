package api

import "github.com/gin-gonic/gin"

func (h handler) downloadPointCloud(c *gin.Context) {
	name, content, err := h.deps.Welding.PointCloud(c.Request.Context(), userID(c), c.Param("id"))
	if err != nil {
		h.errs.write(c, err)
		return
	}
	download(c, name, binaryType, content)
}

func (h handler) getRobotSimulation(c *gin.Context) {
	value, err := h.deps.Welding.Simulation(c.Request.Context(), userID(c), c.Param("id"))
	h.item(c, value, err)
}
